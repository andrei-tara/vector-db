#include "doc_search.h"
#include "platform.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

char *vdb_read_text(const char *path)
{
    FILE *file = vdb_fopen(path, "rb");
    if (file == NULL) {
        perror(path);
        return NULL;
    }
    size_t length = 0, capacity = 4096;
    char *text = malloc(capacity);
    bool ok = text != NULL;
    while (ok) {
        size_t read = fread(text + length, 1, capacity - length - 1, file);
        if (memchr(text + length, 0, read) != NULL) {
            ok = false;
            break;
        }
        length += read;
        if (length < capacity - 1) {
            ok = !ferror(file);
            break;
        }
        char *larger = capacity <= SIZE_MAX / 2 ? realloc(text, capacity * 2) : NULL;
        if (larger == NULL) {
            ok = false;
            break;
        }
        text = larger;
        capacity *= 2;
    }
    fclose(file);
    if (!ok) {
        fprintf(stderr, "Unable to read text from %s. Check the file size and embedded NUL bytes.\n", path);
        free(text);
        return NULL;
    }
    text[length] = '\0';
    return text;
}

static bool reserve_passage(VdbDocumentIndex *index)
{
    size_t capacity = index->capacity == 0 ? 64 : index->capacity * 2;
    if (capacity < index->capacity || capacity > SIZE_MAX / sizeof(VdbPassage) ||
        capacity > SIZE_MAX / sizeof(uint64_t) ||
        capacity > SIZE_MAX / sizeof(float) / VDB_TEXT_DIMENSIONS) {
        return false;
    }
    VdbPassage *passages = realloc(index->passages, capacity * sizeof(*passages));
    if (passages == NULL) {
        return false;
    }
    index->passages = passages;
    uint64_t *ids = realloc(index->vectors.ids, capacity * sizeof(*ids));
    if (ids == NULL) {
        return false;
    }
    index->vectors.ids = ids;
    float *vectors = realloc(index->vectors.vectors, capacity * VDB_TEXT_DIMENSIONS * sizeof(float));
    if (vectors == NULL) {
        return false;
    }
    index->vectors.vectors = vectors;
    index->capacity = capacity;
    return true;
}

typedef struct {
    VdbDocumentIndex *index;
    size_t document;
} IndexPassage;

static bool index_passage(void *context, size_t begin, size_t end, const float *vector)
{
    const IndexPassage *input = context;
    VdbDocumentIndex *index = input->index;
    size_t row = index->vectors.count;
    if (row == index->capacity && !reserve_passage(index)) {
        return false;
    }
    index->passages[row] = (VdbPassage){.document = input->document, .begin = begin, .end = end};
    index->vectors.ids[row] = (uint64_t)row + 1;
    memcpy(index->vectors.vectors + row * VDB_TEXT_DIMENSIONS, vector,
           VDB_TEXT_DIMENSIONS * sizeof(float));
    ++index->vectors.count;
    return true;
}

void vdb_document_index_free(VdbDocumentIndex *index)
{
    free(index->vectors.vectors);
    free(index->vectors.ids);
    free(index->passages);
    *index = (VdbDocumentIndex){0};
}

bool vdb_document_index_build(VdbDocumentIndex *index, const VdbEmbedding *model,
                              const VdbDocument *documents, size_t count, size_t limit)
{
    *index = (VdbDocumentIndex){.vectors = {.dimensions = VDB_TEXT_DIMENSIONS}, .document_count = count};
    IndexPassage input = {.index = index};
    for (size_t row = 0; row < count; ++row) {
        input.document = row;
        VdbEmbedStatus status = vdb_embed_chunks(model, documents[row].text, limit, index_passage, &input);
        if (status != VDB_EMBED_OK) {
            fprintf(stderr, "%s: %s.\n", documents[row].source, vdb_embed_error(status));
            vdb_document_index_free(index);
            return false;
        }
    }
    if (index->vectors.count == 0) {
        fputs("The documents contain no tokens to index.\n", stderr);
        return false;
    }
    return true;
}

size_t vdb_document_search(const VdbDocumentIndex *index, const float *query, size_t k, VdbHit *hits)
{
    size_t rows = index->vectors.count;
    if (k > index->document_count) {
        k = index->document_count;
    }
    if (k > rows) {
        k = rows;
    }
    if (k == 0) {
        return 0;
    }
    bool *seen = calloc(index->document_count, sizeof(*seen));
    VdbHit *candidates = NULL;
    size_t found = SIZE_MAX;
    /* An exact prefix of the passage ranking suffices as soon as it
     * contains k distinct documents. */
    for (size_t limit = k; seen != NULL;) {
        VdbHit *larger = limit <= SIZE_MAX / sizeof(*larger)
            ? realloc(candidates, limit * sizeof(*larger)) : NULL;
        if (larger == NULL) {
            break;
        }
        candidates = larger;
        size_t count = vdb_exact(&index->vectors, query, limit, NULL, candidates);
        memset(seen, 0, index->document_count * sizeof(*seen));
        found = 0;
        for (size_t i = 0; i < count && found < k; ++i) {
            size_t document = index->passages[candidates[i].id - 1].document;
            if (!seen[document]) {
                hits[found++] = candidates[i];
                seen[document] = true;
            }
        }
        if (found == k || limit == rows) {
            break;
        }
        found = SIZE_MAX;
        limit = limit > rows / 2 ? rows : limit * 2;
    }
    free(candidates);
    free(seen);
    return found;
}

static void print_text_span(const char *text, size_t length)
{
    for (size_t i = 0; i < length; ++i) {
        unsigned char byte = (unsigned char)text[i];
        putchar(byte < 0x20 || byte == 0x7f ? ' ' : byte);
    }
}

static void free_documents(VdbDocument *documents, size_t count)
{
    if (documents != NULL) {
        for (size_t i = 0; i < count; ++i) {
            free((void *)documents[i].text);
        }
    }
    free(documents);
}

static VdbDocument *load_documents(char *const *paths, size_t count)
{
    VdbDocument *documents = calloc(count, sizeof(*documents));
    if (documents == NULL) {
        fputs("Unable to allocate document search inputs.\n", stderr);
        return NULL;
    }
    for (size_t i = 0; i < count; ++i) {
        documents[i].source = paths[i];
        documents[i].text = vdb_read_text(paths[i]);
        if (documents[i].text == NULL) {
            free_documents(documents, i);
            return NULL;
        }
    }
    return documents;
}

static bool encode_query(const VdbEmbedding *model, const char *query, float *vector)
{
    VdbEmbedStatus status = vdb_embed_text(model, query, vector);
    if (status != VDB_EMBED_OK) {
        fprintf(stderr, "Query: %s.\n", vdb_embed_error(status));
        return false;
    }
    return true;
}

size_t vdb_saved_document_search(VdbSavedDocumentIndex *saved, const float *query, size_t k, VdbHit *hits)
{
    if (!vdb_saved_document_load_vectors(saved)) {
        return SIZE_MAX;
    }
    size_t found = vdb_document_search(&saved->index, query, k, hits);
    if (found == SIZE_MAX) {
        fputs("Unable to allocate document search results.\n", stderr);
        return SIZE_MAX;
    }
    for (size_t i = 0; i < found; ++i) {
        if (!vdb_saved_document_load_text(saved, saved->index.passages[hits[i].id - 1].document)) {
            return SIZE_MAX;
        }
    }
    return found;
}

static bool print_document_hits(const VdbDocumentIndex *index, const VdbDocument *documents,
                                VdbSavedDocumentIndex *saved, const float *query, size_t k)
{
    if (k > index->document_count) {
        k = index->document_count;
    }
    VdbHit *hits = k <= SIZE_MAX / sizeof(*hits) ? malloc(k * sizeof(*hits)) : NULL;
    if (hits == NULL) {
        fputs("Unable to allocate document search results.\n", stderr);
        return false;
    }
    size_t found = saved == NULL ? vdb_document_search(index, query, k, hits)
                                 : vdb_saved_document_search(saved, query, k, hits);
    if (found == SIZE_MAX) {
        if (saved == NULL) {
            fputs("Unable to allocate document search results.\n", stderr);
        }
        free(hits);
        return false;
    }
    puts("distance\tsource\tbyte_start\tbyte_end\tpassage");
    for (size_t i = 0; i < found; ++i) {
        const VdbPassage *passage = &index->passages[hits[i].id - 1];
        const VdbDocument *document = &documents[passage->document];
        printf("%.17g\t", hits[i].distance);
        print_text_span(document->source, strlen(document->source));
        printf("\t%zu\t%zu\t", passage->begin, passage->end);
        print_text_span(document->text + passage->begin, passage->end - passage->begin);
        putchar('\n');
    }
    free(hits);
    return true;
}

int vdb_search_documents(const char *directory, size_t k, size_t limit, const char *query,
                         char *const *paths, size_t count)
{
    VdbEmbedding *model = vdb_embedding_open(directory);
    if (model == NULL) {
        return 1;
    }
    float query_vector[VDB_TEXT_DIMENSIONS];
    VdbDocument *documents = encode_query(model, query, query_vector) ? load_documents(paths, count) : NULL;
    VdbDocumentIndex index = {0};
    bool ok = documents != NULL && vdb_document_index_build(&index, model, documents, count, limit) &&
              print_document_hits(&index, documents, NULL, query_vector, k);
    free_documents(documents, count);
    vdb_document_index_free(&index);
    vdb_embedding_close(model);
    return ok ? 0 : 1;
}

int vdb_index_documents(const char *path, const char *directory, size_t limit,
                        char *const *paths, size_t count)
{
    if (vdb_path_exists(path)) {
        errno = EEXIST;
        perror(path);
        return 1;
    }
    VdbEmbedding *model = vdb_embedding_open(directory);
    if (model == NULL) {
        return 1;
    }
    VdbDocument *documents = load_documents(paths, count);
    VdbDocumentIndex index = {0};
    bool ok = documents != NULL && vdb_document_index_build(&index, model, documents, count, limit) &&
              vdb_document_index_save(path, &index, documents, vdb_embedding_fingerprint(model));
    if (ok) {
        printf("documents=%zu\npassages=%zu\n", index.document_count, index.vectors.count);
    }
    free_documents(documents, count);
    vdb_document_index_free(&index);
    vdb_embedding_close(model);
    return ok ? 0 : 1;
}

bool vdb_search_saved_documents(VdbSavedDocumentIndex *saved, const VdbEmbedding *model,
                                size_t k, const char *query)
{
    float vector[VDB_TEXT_DIMENSIONS];
    return encode_query(model, query, vector) &&
           print_document_hits(&saved->index, saved->documents, saved, vector, k);
}
