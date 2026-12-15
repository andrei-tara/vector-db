#include "vdb.h"
#include "doc_search.h"

#include <ctype.h>
#include <errno.h>
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#include <windows.h>
#endif

typedef struct {
    size_t k;
    size_t ef;
    uint32_t tag;
    bool use_tag;
    const char *policy_path;
    bool explain;
    bool reorder_graph;
    size_t eligible;
    size_t *rows;
} SearchOptions;

typedef struct {
    VdbStore *store;
    SearchOptions options;
    VdbHit *hits;
    VdbGraph *graph;
    VdbSearchWorkspace *workspace;
} SearchState;

static int usage(FILE *stream)
{
    fputs("Usage:\n"
          "  vector-db init FILE DIMENSIONS\n"
          "  vector-db add FILE ID TAG VECTOR_CSV\n"
          "  vector-db info FILE\n"
          "  vector-db search FILE K VECTOR_CSV|- [--tag TAG]\n"
          "                   [--ef N | --policy FILE [--explain]] [--reorder-graph]\n"
          "  vector-db session FILE K [--tag TAG]\n"
          "                   [--ef N | --policy FILE [--explain]] [--reorder-graph]\n"
          "  vector-db pack-model MODEL_DIR PACKED_MODEL\n"
          "  vector-db embed MODEL TEXT\n"
          "  vector-db search-docs MODEL K CHUNK_TOKENS QUERY DOCUMENT...\n"
          "  vector-db index-docs INDEX MODEL CHUNK_TOKENS DOCUMENT...\n"
          "  vector-db search-doc-index INDEX MODEL K QUERY|-\n"
          "  vector-db bench-chunks MODEL DOCUMENTS_TSV QUERIES_TSV QRELS_TSV CHUNK_TOKENS...\n"
          "  vector-db bench COUNT QUERIES DIMENSIONS\n"
          "  vector-db bench-real EMBEDDINGS [POLICY_OUT]\n"
          "  vector-db bench-real-guarded EMBEDDINGS [POLICY_OUT] [--baseline POLICY]\n",
          stream);
#ifdef VDB_BUILTIN_BLINK_BYTES
    fputs("\nUse --builtin in the MODEL position for the embedded Blink-8M model.\n", stream);
#endif
    return stream == stdout ? 0 : 2;
}

static bool unsigned_number(const char *text, uintmax_t minimum, uintmax_t maximum,
                            uintmax_t *result)
{
    for (const char *digit = text; *digit != '\0'; ++digit) {
        if (*digit < '0' || *digit > '9') {
            return false;
        }
    }
    char *end;
    errno = 0;
    uintmax_t value = strtoumax(text, &end, 10);
    if (text == end || errno == ERANGE || value < minimum || value > maximum) {
        return false;
    }
    *result = value;
    return true;
}

static bool valid_vector(const char *text, size_t dimensions, float *vector)
{
    const char *cursor = text;
    for (size_t axis = 0; axis < dimensions; ++axis) {
        char *end;
        errno = 0;
        float value = strtof(cursor, &end);
        if (end == cursor || !isfinite(value) || (errno == ERANGE && value == 0.0f)) {
            return false;
        }
        while (isspace((unsigned char)*end)) {
            ++end;
        }
        char expected = axis + 1 < dimensions ? ',' : '\0';
        if (*end != expected) {
            return false;
        }
        vector[axis] = value;
        if (expected == ',') {
            cursor = end + 1;
        }
    }
    return true;
}

static int init(const char *path, const char *dimension)
{
    uintmax_t dimensions;
    if (!unsigned_number(dimension, 1, VDB_MAX_DIMENSIONS, &dimensions)) {
        fprintf(stderr, "Dimensions must be between 1 and %u.\n", VDB_MAX_DIMENSIONS);
        return 2;
    }
    return vdb_store_init(path, (size_t)dimensions) ? 0 : 1;
}

static int add(const char *path, const char *id_text, const char *tag_text,
               const char *vector_text)
{
    uintmax_t id;
    uintmax_t tag;
    if (!unsigned_number(id_text, 0, UINT64_MAX, &id) ||
        !unsigned_number(tag_text, 0, UINT32_MAX, &tag)) {
        fputs("Expected an unsigned 64-bit ID and unsigned 32-bit tag.\n", stderr);
        return 2;
    }
    VdbStore *store = vdb_store_open(path, true);
    if (store == NULL) {
        return 1;
    }
    size_t dimensions = vdb_store_data(store)->dimensions;
    float vector[VDB_MAX_DIMENSIONS];
    bool ok = valid_vector(vector_text, dimensions, vector);
    if (ok) {
        ok = vdb_store_add(store, (uint64_t)id, (uint32_t)tag, vector);
    } else {
        fprintf(stderr, "Expected %zu comma-separated finite float32 components.\n", dimensions);
    }
    vdb_store_close(store);
    return ok ? 0 : 1;
}

static int info(const char *path)
{
    VdbStore *store = vdb_store_open(path, false);
    if (store == NULL) {
        return 1;
    }
    const VdbData *data = vdb_store_data(store);
    printf("dimensions=%zu\nrecords=%zu\n", data->dimensions, data->count);
    vdb_store_close(store);
    return 0;
}

static bool parse_search(int argc, char **argv, int first_flag, SearchOptions *options)
{
    uintmax_t value;
    if (!unsigned_number(argv[3], 1, SIZE_MAX, &value)) {
        fputs("Expected positive K.\n", stderr);
        return false;
    }
    options->k = (size_t)value;
    for (int index = first_flag; index < argc; ++index) {
        const char *flag = argv[index];
        if (strcmp(flag, "--explain") == 0 && !options->explain) {
            options->explain = true;
            continue;
        }
        if (strcmp(flag, "--reorder-graph") == 0 && !options->reorder_graph) {
            options->reorder_graph = true;
            continue;
        }
        if (index + 1 >= argc) {
            fprintf(stderr, "Missing argument for %s.\n", flag);
            return false;
        }
        const char *argument = argv[++index];
        if (strcmp(flag, "--ef") == 0 && options->ef == 0 &&
            unsigned_number(argument, 1, SIZE_MAX, &value)) {
            options->ef = (size_t)value;
        } else if (strcmp(flag, "--tag") == 0 && !options->use_tag &&
                   unsigned_number(argument, 0, UINT32_MAX, &value)) {
            options->tag = (uint32_t)value;
            options->use_tag = true;
        } else if (strcmp(flag, "--policy") == 0 && options->policy_path == NULL) {
            options->policy_path = argument;
        } else {
            fprintf(stderr, "Invalid or repeated search option %s.\n", flag);
            return false;
        }
    }
    if (options->policy_path != NULL && options->ef != 0) {
        fputs("Use either --policy or --ef.\n", stderr);
        return false;
    }
    if (options->explain && options->policy_path == NULL) {
        fputs("--explain requires --policy.\n", stderr);
        return false;
    }
    if (options->reorder_graph && options->ef == 0 && options->policy_path == NULL) {
        fputs("--reorder-graph requires --ef or --policy.\n", stderr);
        return false;
    }
    return true;
}

static bool resolve_plan(const VdbData *data, size_t requested_k, SearchOptions *options)
{
    if (options->policy_path == NULL) {
        return true;
    }
    VdbPlanPolicy policy;
    if (!vdb_plan_load(options->policy_path, &policy)) {
        return false;
    }

    if (!options->use_tag) {
        options->eligible = data->count;
    } else {
        for (size_t row = 0; row < data->count; ++row) {
            options->eligible += data->tags[row] == options->tag;
        }
    }
    options->ef = vdb_plan_ef(&policy, data, requested_k, options->eligible);
    if (options->explain) {
        size_t bucket = vdb_plan_bucket(options->eligible, data->count);
        unsigned minimum = bucket == VDB_PLAN_BUCKETS ? 0 : vdb_plan_percentages[bucket];
        fprintf(stderr, "plan=%s eligible=%zu total=%zu bucket_min_pct=%u ef=%zu target_recall=%.6g\n",
                options->ef == 0 ? "exact" : "hnsw", options->eligible, data->count,
                minimum, options->ef, policy.target_recall);
    }
    return true;
}

static bool collect_plan_rows(const VdbData *data, SearchOptions *options)
{
    if (options->policy_path == NULL || !options->use_tag || options->eligible == 0) {
        return true;
    }
    if (options->eligible > SIZE_MAX / sizeof(*options->rows)) {
        fputs("Matching row list exceeds addressable memory.\n", stderr);
        return false;
    }
    options->rows = malloc(options->eligible * sizeof(*options->rows));
    if (options->rows == NULL) {
        fputs("Unable to allocate matching row list.\n", stderr);
        return false;
    }
    size_t index = 0;
    for (size_t row = 0; row < data->count; ++row) {
        if (data->tags[row] == options->tag) {
            options->rows[index++] = row;
        }
    }
    return true;
}

static size_t run_query(const SearchState *state, const char *text)
{
    const VdbData *data = vdb_store_data(state->store);
    const SearchOptions *options = &state->options;
    float query[VDB_MAX_DIMENSIONS];
    if (!valid_vector(text, data->dimensions, query)) {
        fprintf(stderr, "Expected %zu comma-separated finite float32 components.\n",
                data->dimensions);
        return SIZE_MAX;
    }
    const uint32_t *tag = options->use_tag ? &options->tag : NULL;
    size_t count;
    if (options->policy_path != NULL) {
        bool fallback;
        count = vdb_plan_search_with_workspace(data, state->graph, state->workspace, query,
                                               options->k, tag, options->rows, options->eligible,
                                               options->ef, state->hits, &fallback);
        if (fallback && options->explain) {
            fputs("fallback=exact reason=insufficient_hnsw_hits\n", stderr);
        }
    } else if (state->graph != NULL) {
        count = vdb_graph_search_with_workspace(state->graph, state->workspace, query,
                                                options->k, options->ef, tag, state->hits);
    } else {
        count = vdb_exact(data, query, options->k, tag, state->hits);
    }
    if (count == SIZE_MAX) {
        fputs("Unable to allocate query workspace.\n", stderr);
    }
    return count;
}

static void print_hits(const VdbHit *hits, size_t count)
{
    for (size_t row = 0; row < count; ++row) {
        printf("%" PRIu64 "\t%.17g\n", hits[row].id, hits[row].distance);
    }
}

/* Read one query, including a final line without a terminating newline. */
static int read_query_line(char **line, size_t *capacity)
{
    size_t length = 0;
    int next;
    while ((next = getchar()) != EOF) {
        if (next == 0) {
            fputs("Unexpected NUL byte in query input.\n", stderr);
            return -1;
        }
        if (length + 1 >= *capacity) {
            if (*capacity > SIZE_MAX / 2) {
                fputs("Query input is too long.\n", stderr);
                return -1;
            }
            size_t larger = *capacity == 0 ? 256 : *capacity * 2;
            char *replacement = realloc(*line, larger);
            if (replacement == NULL) {
                perror("Allocate query input");
                return -1;
            }
            *line = replacement;
            *capacity = larger;
        }
        (*line)[length++] = (char)next;
        if (next == '\n') {
            break;
        }
    }
    if (ferror(stdin)) {
        perror("Read query input");
        return -1;
    }
    if (length == 0) {
        return 0;
    }
    (*line)[length] = '\0';
    return 1;
}

static bool binary_input(void)
{
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) == -1) {
        perror("Set binary query input");
        return false;
    }
#endif
    return true;
}

static bool run_batch(const SearchState *state)
{
    if (!binary_input()) {
        return false;
    }
    char *line = NULL;
    size_t capacity = 0;
    int status;
    while ((status = read_query_line(&line, &capacity)) > 0) {
        size_t count = run_query(state, line);
        if (count == SIZE_MAX) {
            status = -1;
            break;
        }
        print_hits(state->hits, count);
        putchar('\n');
    }
    free(line);
    return status == 0;
}

static void close_search(SearchState *state)
{
    vdb_search_workspace_free(state->workspace);
    vdb_graph_free(state->graph);
    free(state->hits);
    free(state->options.rows);
    vdb_store_close(state->store);
}

static bool open_search(SearchState *state, const char *path,
                        const SearchOptions *requested, bool reuse_workspace)
{
    *state = (SearchState){.options = *requested};
    bool may_use_graph = requested->ef != 0 || requested->policy_path != NULL;
    if (requested->reorder_graph) {
        state->graph = vdb_graph_load_layout(path, &state->store);
    }
    bool layout_hit = state->graph != NULL;
    if (!layout_hit) {
        state->store = vdb_store_snapshot(path, may_use_graph);
    }
    if (state->store == NULL) {
        return false;
    }
    const VdbData *data = vdb_store_data(state->store);
    SearchOptions *options = &state->options;
    if (options->k > data->count) {
        options->k = data->count;
    }
    if (options->k > SIZE_MAX / sizeof(VdbHit)) {
        fputs("Requested result set exceeds addressable memory.\n", stderr);
        close_search(state);
        return false;
    }
    if (!resolve_plan(data, requested->k, options)) {
        close_search(state);
        return false;
    }
    if (options->k == 0) {
        return true;
    }
    state->hits = malloc(options->k * sizeof(*state->hits));
    if (options->ef == 0) {
        vdb_graph_free(state->graph);
        state->graph = NULL;
    } else if (!layout_hit) {
        state->graph = vdb_graph_cached(state->store, path, options->explain);
    }
    if (state->hits == NULL || (options->ef != 0 && state->graph == NULL)) {
        fputs("Unable to allocate vector index or results.\n", stderr);
        close_search(state);
        return false;
    }
    if (state->graph != NULL && options->reorder_graph && !layout_hit) {
        if (!vdb_graph_reorder(state->graph)) {
            fputs("Unable to reorder the HNSW graph.\n", stderr);
            close_search(state);
            return false;
        }
        bool saved = vdb_graph_save_layout(path, state->store, state->graph);
        if (options->explain) {
            fprintf(stderr, "graph_layout=reordered\nlayout_cache=miss saved=%s\n", saved ? "yes" : "no");
        }
    } else if (state->graph != NULL && layout_hit && options->explain) {
        fputs("layout_cache=hit\n", stderr);
        fprintf(stderr, "layout_storage=%s\n", vdb_store_layout_is_mapped(state->store) ? "mapped" : "buffered");
    }
    if (!collect_plan_rows(data, options)) {
        close_search(state);
        return false;
    }
    if (state->graph != NULL && reuse_workspace) {
        state->workspace = vdb_search_workspace_create(data->count);
        if (state->workspace == NULL) {
            fputs("Unable to allocate query workspace.\n", stderr);
            close_search(state);
            return false;
        }
    }
    return true;
}

static int search(int argc, char **argv)
{
    SearchOptions options = {0};
    if (!parse_search(argc, argv, 5, &options)) {
        return 2;
    }
    SearchState state;
    bool batch = strcmp(argv[4], "-") == 0;
    if (!open_search(&state, argv[2], &options, batch)) {
        return 1;
    }
    bool ok;
    if (batch) {
        ok = run_batch(&state);
    } else {
        size_t count = run_query(&state, argv[4]);
        ok = count != SIZE_MAX;
        if (ok) {
            print_hits(state.hits, count);
        }
    }
    close_search(&state);
    return ok ? 0 : 1;
}

static void print_ready(const SearchState *state)
{
    const VdbData *data = vdb_store_data(state->store);
    printf("ready\t%zu\t%zu\n", data->dimensions, data->count);
}

static bool flush_response(void)
{
    if (fflush(stdout) == EOF || ferror(stdout)) {
        fputs("Unable to write session response.\n", stderr);
        return false;
    }
    return true;
}

static int session(int argc, char **argv)
{
    SearchOptions options = {0};
    if (!parse_search(argc, argv, 4, &options)) {
        return 2;
    }
    SearchState state;
    if (!binary_input() || !open_search(&state, argv[2], &options, true)) {
        return 1;
    }
    print_ready(&state);
    char *line = NULL;
    size_t capacity = 0;
    int status = -1;
    while (flush_response() && (status = read_query_line(&line, &capacity)) > 0) {
        if (strcmp(line, "refresh\n") == 0 || strcmp(line, "refresh\r\n") == 0 ||
            strcmp(line, "refresh") == 0) {
            SearchState replacement;
            if (open_search(&replacement, argv[2], &options, true)) {
                close_search(&state);
                state = replacement;
                print_ready(&state);
            } else {
                fputs("error\tUnable to refresh the snapshot.\n", stdout);
            }
            continue;
        }
        size_t count = run_query(&state, line);
        if (count == SIZE_MAX) {
            fputs("error\tUnable to search the snapshot.\n", stdout);
            continue;
        }
        printf("hits\t%zu\n", count);
        print_hits(state.hits, count);
    }
    free(line);
    close_search(&state);
    return status == 0 ? 0 : 1;
}

static int embed(const char *model_path, const char *text)
{
    VdbEmbedding *model = vdb_embedding_open(model_path);
    if (model == NULL) {
        return 1;
    }
    float vector[VDB_TEXT_DIMENSIONS];
    VdbEmbedStatus status = vdb_embed_text(model, text, vector);
    vdb_embedding_close(model);
    if (status != VDB_EMBED_OK) {
        fprintf(stderr, "%s.\n", vdb_embed_error(status));
        return 1;
    }
    for (size_t i = 0; i < VDB_TEXT_DIMENSIONS; ++i) {
        printf("%s%.9g", i == 0 ? "" : ",", (double)vector[i]);
    }
    putchar('\n');
    return 0;
}

static bool search_document_batch(VdbSavedDocumentIndex *saved, const VdbEmbedding *model, size_t k)
{
    if (!binary_input()) {
        return false;
    }
    char *line = NULL;
    size_t capacity = 0;
    int status;
    while ((status = read_query_line(&line, &capacity)) > 0) {
        if (!vdb_search_saved_documents(saved, model, k, line)) {
            status = -1;
            break;
        }
        if (putchar('\n') == EOF || fflush(stdout) == EOF) {
            fputs("Unable to write document search results.\n", stderr);
            status = -1;
            break;
        }
    }
    free(line);
    return status == 0;
}

static int search_document_index(const char *path, const char *model_path, size_t k, const char *query)
{
    VdbEmbedding *model = vdb_embedding_open(model_path);
    if (model == NULL) {
        return 1;
    }
    VdbSavedDocumentIndex saved;
    bool ok = vdb_saved_document_index_open(&saved, path, vdb_embedding_fingerprint(model));
    if (ok) {
        ok = strcmp(query, "-") == 0 ? search_document_batch(&saved, model, k)
                                     : vdb_search_saved_documents(&saved, model, k, query);
    }
    vdb_saved_document_index_close(&saved);
    vdb_embedding_close(model);
    return ok ? 0 : 1;
}

static int benchmark_chunks(int argc, char **argv)
{
    size_t count = (size_t)(argc - 6);
    size_t *limits = calloc(count, sizeof(*limits));
    if (limits == NULL) {
        fputs("Unable to allocate the chunk size list.\n", stderr);
        return 1;
    }
    for (size_t i = 0; i < count; ++i) {
        uintmax_t limit;
        if (!unsigned_number(argv[i + 6], 1, VDB_TEXT_MAX_TOKENS, &limit)) {
            fprintf(stderr, "Chunk size must be between 1 and %d WordPiece tokens.\n", VDB_TEXT_MAX_TOKENS);
            free(limits);
            return 2;
        }
        limits[i] = (size_t)limit;
    }
    int result = vdb_benchmark_chunks(argv[2], argv[3], argv[4], argv[5], limits, count);
    free(limits);
    return result;
}

static int run_cli(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "--help") == 0) {
        return usage(stdout);
    }
    if (argc < 2) {
        return usage(stderr);
    }
    if (argc == 4 && strcmp(argv[1], "init") == 0) {
        return init(argv[2], argv[3]);
    }
    if (argc == 6 && strcmp(argv[1], "add") == 0) {
        return add(argv[2], argv[3], argv[4], argv[5]);
    }
    if (argc == 3 && strcmp(argv[1], "info") == 0) {
        return info(argv[2]);
    }
    if (argc >= 5 && strcmp(argv[1], "search") == 0) {
        return search(argc, argv);
    }
    if (argc >= 4 && strcmp(argv[1], "session") == 0) {
        return session(argc, argv);
    }
    if (argc == 4 && strcmp(argv[1], "pack-model") == 0) {
        return vdb_embedding_pack(argv[2], argv[3]) ? 0 : 1;
    }
    if (argc == 4 && strcmp(argv[1], "embed") == 0) {
        return embed(argv[2], argv[3]);
    }
    if (argc >= 7 && strcmp(argv[1], "search-docs") == 0) {
        uintmax_t k, limit;
        if (!unsigned_number(argv[3], 1, SIZE_MAX, &k) ||
            !unsigned_number(argv[4], 1, VDB_TEXT_MAX_TOKENS, &limit)) {
            fprintf(stderr, "Expected positive K and a chunk size between 1 and %d WordPiece tokens.\n",
                    VDB_TEXT_MAX_TOKENS);
            return 2;
        }
        return vdb_search_documents(argv[2], (size_t)k, (size_t)limit, argv[5],
                                    argv + 6, (size_t)(argc - 6));
    }
    if (argc >= 6 && strcmp(argv[1], "index-docs") == 0) {
        uintmax_t limit;
        if (!unsigned_number(argv[4], 1, VDB_TEXT_MAX_TOKENS, &limit)) {
            fprintf(stderr, "Chunk size must be between 1 and %d WordPiece tokens.\n", VDB_TEXT_MAX_TOKENS);
            return 2;
        }
        return vdb_index_documents(argv[2], argv[3], (size_t)limit, argv + 5, (size_t)(argc - 5));
    }
    if (argc == 6 && strcmp(argv[1], "search-doc-index") == 0) {
        uintmax_t k;
        if (!unsigned_number(argv[4], 1, SIZE_MAX, &k)) {
            fputs("Expected positive K.\n", stderr);
            return 2;
        }
        return search_document_index(argv[2], argv[3], (size_t)k, argv[5]);
    }
    if (argc >= 7 && strcmp(argv[1], "bench-chunks") == 0) {
        return benchmark_chunks(argc, argv);
    }
    if (argc == 5 && strcmp(argv[1], "bench") == 0) {
        uintmax_t count;
        uintmax_t queries;
        uintmax_t dimensions;
        if (!unsigned_number(argv[2], 1, SIZE_MAX, &count) ||
            !unsigned_number(argv[3], 1, SIZE_MAX, &queries) ||
            !unsigned_number(argv[4], 1, SIZE_MAX, &dimensions)) {
            fputs("Expected positive benchmark counts and dimensions.\n", stderr);
            return 2;
        }
        return vdb_benchmark((size_t)count, (size_t)queries, (size_t)dimensions);
    }
    if ((argc == 3 || argc == 4) && strcmp(argv[1], "bench-real") == 0) {
        return vdb_benchmark_embeddings(argv[2], argc == 4 ? argv[3] : NULL);
    }
    if (argc >= 3 && strcmp(argv[1], "bench-real-guarded") == 0) {
        const char *policy_out = NULL;
        const char *baseline = NULL;
        int arg = 3;
        if (arg < argc && strcmp(argv[arg], "--baseline") != 0) {
            if (strncmp(argv[arg], "--", 2) == 0) {
                return usage(stderr);
            }
            policy_out = argv[arg++];
        }
        if (arg < argc) {
            if (argc - arg != 2 || strcmp(argv[arg], "--baseline") != 0) {
                return usage(stderr);
            }
            baseline = argv[arg + 1];
        }
        return vdb_benchmark_embeddings_guarded(argv[2], policy_out, baseline);
    }
    return usage(stderr);
}

static int run_command(int argc, char **argv)
{
    int status = run_cli(argc, argv);
    if ((fflush(stdout) == EOF || ferror(stdout)) && status == 0) {
        fputs("Unable to write command output.\n", stderr);
        return 1;
    }
    return status;
}

#ifdef _WIN32
int wmain(int argc, wchar_t **wide_argv)
{
    char **argv = calloc((size_t)argc + 1, sizeof(*argv));
    if (argv == NULL) {
        perror("Allocate command arguments");
        return 1;
    }
    int converted = 0;
    for (; converted < argc; ++converted) {
        const wchar_t *argument = wide_argv[converted];
        int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argument, -1, NULL, 0, NULL, NULL);
        if (size == 0) {
            break;
        }
        argv[converted] = malloc((size_t)size);
        if (argv[converted] == NULL) {
            break;
        }
        if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argument, -1,
                                argv[converted], size, NULL, NULL) == 0) {
            free(argv[converted]);
            break;
        }
    }
    int status = 1;
    if (converted != argc) {
        fputs("Unable to convert command arguments to UTF-8.\n", stderr);
    } else {
        status = run_command(argc, argv);
    }
    for (int index = 0; index < converted; ++index) {
        free(argv[index]);
    }
    free(argv);
    return status;
}
#else
int main(int argc, char **argv)
{
    return run_command(argc, argv);
}
#endif
