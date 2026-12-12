#include "vdb.h"

#include <ctype.h>
#include <errno.h>
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    size_t k;
    size_t ef;
    uint32_t tag;
    bool use_tag;
    const char *policy_path;
    bool explain;
    size_t eligible;
    size_t *rows;
} SearchOptions;

static int usage(FILE *stream)
{
    fputs("Usage:\n"
          "  vector-db init FILE DIMENSIONS\n"
          "  vector-db add FILE ID TAG VECTOR_CSV\n"
          "  vector-db info FILE\n"
          "  vector-db search FILE K VECTOR_CSV|- [--tag TAG]\n"
          "                   [--ef N | --policy FILE [--explain]]\n"
          "  vector-db bench COUNT QUERIES DIMENSIONS\n"
          "  vector-db bench-real EMBEDDINGS [POLICY_OUT]\n"
          "  vector-db bench-real-guarded EMBEDDINGS [POLICY_OUT] [--baseline POLICY]\n",
          stream);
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

static bool parse_search(int argc, char **argv, SearchOptions *options)
{
    uintmax_t value;
    if (!unsigned_number(argv[3], 1, SIZE_MAX, &value)) {
        fputs("Expected positive K.\n", stderr);
        return false;
    }
    options->k = (size_t)value;
    for (int index = 5; index < argc; ++index) {
        const char *flag = argv[index];
        if (strcmp(flag, "--explain") == 0 && !options->explain) {
            options->explain = true;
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
        if (options->eligible != 0) {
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

static bool run_query(const VdbData *data, const VdbGraph *graph, const char *text,
                      const SearchOptions *options, VdbHit *out)
{
    float query[VDB_MAX_DIMENSIONS];
    if (!valid_vector(text, data->dimensions, query)) {
        fprintf(stderr, "Expected %zu comma-separated finite float32 components.\n",
                data->dimensions);
        return false;
    }
    const uint32_t *tag = options->use_tag ? &options->tag : NULL;
    size_t count;
    if (options->policy_path != NULL) {
        bool fallback;
        count = vdb_plan_search(data, graph, query, options->k, tag, options->rows,
                                options->eligible, options->ef, out, &fallback);
        if (fallback && options->explain) {
            fputs("fallback=exact reason=insufficient_hnsw_hits\n", stderr);
        }
    } else if (graph != NULL) {
        count = vdb_graph_search(graph, query, options->k, options->ef, tag, out);
    } else {
        count = vdb_exact(data, query, options->k, tag, out);
    }
    if (count == SIZE_MAX) {
        fputs("Unable to allocate query workspace.\n", stderr);
        return false;
    }
    for (size_t row = 0; row < count; ++row) {
        printf("%" PRIu64 "\t%.17g\n", out[row].id, out[row].distance);
    }
    return true;
}

static bool run_batch(const VdbData *data, const VdbGraph *graph,
                      const SearchOptions *options, VdbHit *out)
{
    char *line = NULL;
    size_t capacity = 0;
    ssize_t length;
    bool ok = true;
    while ((length = getline(&line, &capacity, stdin)) >= 0) {
        if (memchr(line, '\0', (size_t)length) != NULL) {
            fputs("Unexpected NUL byte in query input.\n", stderr);
            ok = false;
            break;
        }
        if (!run_query(data, graph, line, options, out)) {
            ok = false;
            break;
        }
        putchar('\n');
    }
    if (ok && !feof(stdin)) {
        perror("Read query input");
        ok = false;
    }
    free(line);
    return ok;
}

static int search(int argc, char **argv)
{
    SearchOptions options = {0};
    if (!parse_search(argc, argv, &options)) {
        return 2;
    }
    VdbStore *store = vdb_store_open(argv[2], false);
    if (store == NULL) {
        return 1;
    }
    const VdbData *data = vdb_store_data(store);
    size_t requested_k = options.k;
    if (options.k > data->count) {
        options.k = data->count;
    }
    if (options.k > SIZE_MAX / sizeof(VdbHit)) {
        fputs("Requested result set exceeds addressable memory.\n", stderr);
        vdb_store_close(store);
        return 1;
    }
    if (!resolve_plan(data, requested_k, &options)) {
        vdb_store_close(store);
        return 1;
    }
    VdbHit *hits = options.k != 0 ? malloc(options.k * sizeof(*hits)) : NULL;
    VdbGraph *graph = options.ef != 0 && options.k != 0 ? vdb_graph_build(data) : NULL;
    bool ok = options.k == 0 || (hits != NULL && (options.ef == 0 || graph != NULL));
    if (!ok) {
        fputs("Unable to allocate vector index or results.\n", stderr);
    } else if (strcmp(argv[4], "-") == 0) {
        ok = run_batch(data, graph, &options, hits);
    } else {
        ok = run_query(data, graph, argv[4], &options, hits);
    }
    vdb_graph_free(graph);
    free(hits);
    free(options.rows);
    vdb_store_close(store);
    return ok ? 0 : 1;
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

int main(int argc, char **argv)
{
    int status = run_cli(argc, argv);
    if ((fflush(stdout) == EOF || ferror(stdout)) && status == 0) {
        fputs("Unable to write command output.\n", stderr);
        return 1;
    }
    return status;
}
