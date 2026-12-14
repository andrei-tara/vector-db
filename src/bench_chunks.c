#include "doc_search.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    char *storage;
    VdbDocument *rows;
    size_t count;
} Catalog;

typedef struct {
    size_t labeled_queries;
    size_t *relevant_counts;
    bool *relevance;
} Judgments;

static char *next_line(char **cursor)
{
    char *line = *cursor;
    if (*line == '\0') {
        return NULL;
    }
    char *end = strchr(line, '\n');
    if (end == NULL) {
        end = line + strlen(line);
        *cursor = end;
    } else {
        *cursor = end + 1;
        *end = '\0';
    }
    if (end > line && end[-1] == '\r') {
        end[-1] = '\0';
    }
    return line;
}

static int source_order(const void *first, const void *second)
{
    const VdbDocument *a = first;
    const VdbDocument *b = second;
    return strcmp(a->source, b->source);
}

static size_t find_source(const Catalog *catalog, const char *source)
{
    const VdbDocument key = {.source = source};
    const VdbDocument *row = bsearch(&key, catalog->rows, catalog->count, sizeof(key), source_order);
    return row == NULL ? SIZE_MAX : (size_t)(row - catalog->rows);
}

static bool read_catalog(const char *path, Catalog *catalog)
{
    catalog->storage = vdb_read_text(path);
    if (catalog->storage == NULL) {
        return false;
    }
    size_t capacity = 1;
    for (const char *p = catalog->storage; *p != '\0'; ++p) {
        if (*p == '\n') {
            ++capacity;
        }
    }
    catalog->rows = calloc(capacity, sizeof(*catalog->rows));
    if (catalog->rows == NULL) {
        fputs("Unable to allocate a text catalog.\n", stderr);
        return false;
    }
    char *cursor = catalog->storage;
    char *line;
    while ((line = next_line(&cursor)) != NULL) {
        char *tab = strchr(line, '\t');
        if (tab == NULL || tab == line || tab[1] == '\0' || strchr(tab + 1, '\t') != NULL) {
            fprintf(stderr, "%s: expected an ID and text separated by one tab on line %zu.\n",
                    path, catalog->count + 1);
            return false;
        }
        *tab = '\0';
        catalog->rows[catalog->count++] = (VdbDocument){.source = line, .text = tab + 1};
    }
    if (catalog->count == 0) {
        fprintf(stderr, "%s: the text catalog is empty.\n", path);
        return false;
    }
    qsort(catalog->rows, catalog->count, sizeof(*catalog->rows), source_order);
    for (size_t i = 1; i < catalog->count; ++i) {
        if (source_order(&catalog->rows[i - 1], &catalog->rows[i]) == 0) {
            fprintf(stderr, "%s: duplicate ID %s.\n", path, catalog->rows[i].source);
            return false;
        }
    }
    return true;
}

static bool read_qrels(const char *path, const Catalog *documents, const Catalog *queries, Judgments *qrels)
{
    char *storage = vdb_read_text(path);
    if (storage == NULL) {
        return false;
    }
    char *cursor = storage;
    char *header = next_line(&cursor);
    bool ok = header != NULL && strcmp(header, "query-id\tcorpus-id\tscore") == 0;
    char *line;
    while (ok && (line = next_line(&cursor)) != NULL) {
        char *document = strchr(line, '\t');
        char *score = document == NULL ? NULL : strchr(document + 1, '\t');
        if (score == NULL || (strcmp(score + 1, "0") != 0 && strcmp(score + 1, "1") != 0)) {
            ok = false;
            break;
        }
        *document++ = '\0';
        *score++ = '\0';
        size_t query_row = find_source(queries, line);
        size_t document_row = find_source(documents, document);
        if (query_row == SIZE_MAX || document_row == SIZE_MAX) {
            ok = false;
            break;
        }
        size_t cell = query_row * documents->count + document_row;
        if (*score == '1' && !qrels->relevance[cell]) {
            qrels->relevance[cell] = true;
            if (qrels->relevant_counts[query_row]++ == 0) {
                ++qrels->labeled_queries;
            }
        }
    }
    free(storage);
    if (!ok || qrels->labeled_queries == 0) {
        fprintf(stderr, "%s: expected binary qrels for known query and document IDs.\n", path);
        return false;
    }
    return true;
}

static bool measure_chunks(const VdbEmbedding *model, const Catalog *documents,
                           const Catalog *queries, const Judgments *qrels,
                           const float *embeddings, size_t limit)
{
    VdbDocumentIndex index;
    if (!vdb_document_index_build(&index, model, documents->rows, documents->count, limit)) {
        return false;
    }
    enum { K = 10 };
    double discount[K];
    for (size_t rank = 0; rank < K; ++rank) {
        discount[rank] = 1.0 / log2((double)rank + 2.0);
    }
    double ndcg_sum = 0.0, recall_sum = 0.0, reciprocal_sum = 0.0;
    for (size_t q = 0; q < queries->count; ++q) {
        size_t relevant = qrels->relevant_counts[q];
        if (relevant == 0) {
            continue;
        }
        VdbHit hits[K];
        size_t count = vdb_document_search(&index, embeddings + q * VDB_TEXT_DIMENSIONS, K, hits);
        if (count == SIZE_MAX) {
            fputs("Unable to allocate chunk benchmark results.\n", stderr);
            vdb_document_index_free(&index);
            return false;
        }
        double dcg = 0.0, ideal = 0.0;
        size_t matched = 0;
        for (size_t rank = 0; rank < K && rank < relevant; ++rank) {
            ideal += discount[rank];
        }
        for (size_t rank = 0; rank < count; ++rank) {
            size_t row = index.passages[hits[rank].id - 1].document;
            if (qrels->relevance[q * documents->count + row]) {
                dcg += discount[rank];
                if (matched++ == 0) {
                    reciprocal_sum += 1.0 / (double)(rank + 1);
                }
            }
        }
        ndcg_sum += dcg / ideal;
        recall_sum += (double)matched / (double)relevant;
    }
    double denominator = (double)qrels->labeled_queries;
    printf("%zu\t%zu\t%zu\t%.5f\t%.5f\t%.5f\n",
           limit, index.vectors.count, qrels->labeled_queries,
           ndcg_sum / denominator, recall_sum / denominator, reciprocal_sum / denominator);
    vdb_document_index_free(&index);
    return true;
}

int vdb_benchmark_chunks(const char *directory, const char *documents_path,
                         const char *queries_path, const char *qrels_path,
                         const size_t *limits, size_t limit_count)
{
    Catalog documents = {0}, queries = {0};
    Judgments qrels = {0};
    VdbEmbedding *model = NULL;
    float *embeddings = NULL;
    bool ok = read_catalog(documents_path, &documents) && read_catalog(queries_path, &queries);
    if (!ok) {
        goto done;
    }
    if (queries.count > SIZE_MAX / documents.count / sizeof(*qrels.relevance) ||
        queries.count > SIZE_MAX / VDB_TEXT_DIMENSIONS / sizeof(*embeddings)) {
        fputs("The chunk benchmark is too large.\n", stderr);
        ok = false;
        goto done;
    }
    qrels.relevant_counts = calloc(queries.count, sizeof(*qrels.relevant_counts));
    qrels.relevance = calloc(queries.count * documents.count, sizeof(*qrels.relevance));
    embeddings = malloc(queries.count * VDB_TEXT_DIMENSIONS * sizeof(*embeddings));
    if (qrels.relevant_counts == NULL || qrels.relevance == NULL || embeddings == NULL) {
        fputs("Unable to allocate chunk benchmark inputs.\n", stderr);
        ok = false;
        goto done;
    }
    model = vdb_embedding_open(directory);
    ok = model != NULL && read_qrels(qrels_path, &documents, &queries, &qrels);
    if (!ok) {
        goto done;
    }
    for (size_t q = 0; q < queries.count; ++q) {
        if (qrels.relevant_counts[q] == 0) {
            continue;
        }
        VdbEmbedStatus status = vdb_embed_text(model, queries.rows[q].text, embeddings + q * VDB_TEXT_DIMENSIONS);
        if (status != VDB_EMBED_OK) {
            fprintf(stderr, "Query %s: %s.\n", queries.rows[q].source, vdb_embed_error(status));
            ok = false;
            goto done;
        }
    }
    puts("chunk_tokens\tpassages\tqueries\tndcg@10\trecall@10\tmrr@10");
    for (size_t i = 0; i < limit_count && ok; ++i) {
        ok = measure_chunks(model, &documents, &queries, &qrels, embeddings, limits[i]);
    }
done:
    free(documents.rows);
    free(documents.storage);
    free(queries.rows);
    free(queries.storage);
    free(qrels.relevance);
    free(qrels.relevant_counts);
    free(embeddings);
    vdb_embedding_close(model);
    return ok ? 0 : 1;
}
