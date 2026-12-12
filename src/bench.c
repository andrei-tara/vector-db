#include "vdb.h"

#include <errno.h>
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum {
    BENCH_K           = 10,
    BENCH_CLUSTERS    = 16,
    BENCH_MAX_COUNT   = 50000,
    BENCH_MAX_QUERIES = 1000,
    BENCH_MAX_DIMS    = 256
};

/* #region Deterministic Data */

static uint64_t next_random(uint64_t *state)
{
    *state = *state * UINT64_C(6364136223846793005) + UINT64_C(1442695040888963407);
    return *state;
}

static float uniform(uint64_t *state)
{
    return (float)(next_random(state) >> 40) / 16777216.0f;
}

static float noise(uint64_t *state)
{
    float value = -3.0f;
    for (size_t i = 0; i < 6; ++i) {
        value += uniform(state);
    }
    return value;
}

static int make_data(VdbData *data, float **queries, size_t query_count)
{
    uint64_t center_seed = UINT64_C(0x52f189a603b8c72d);
    uint64_t corpus_seed = UINT64_C(0x714e6b2a4d9530cf);
    uint64_t query_seed  = UINT64_C(0x9c6830fa125d47b1);
    size_t dimensions   = data->dimensions;
    float *centers      = malloc(BENCH_CLUSTERS * dimensions * sizeof(*centers));

    data->ids     = malloc(data->count * sizeof(*data->ids));
    data->tags    = malloc(data->count * sizeof(*data->tags));
    data->vectors = malloc(data->count * dimensions * sizeof(*data->vectors));
    *queries      = malloc(query_count * dimensions * sizeof(**queries));
    if (!centers || !data->ids || !data->tags || !data->vectors || !*queries) {
        free(centers);
        fprintf(stderr, "benchmark: unable to allocate corpus and queries\n");
        return 1;
    }

    for (size_t i = 0; i < BENCH_CLUSTERS * dimensions; ++i) {
        centers[i] = 8.0f * uniform(&center_seed) - 4.0f;
    }
    for (size_t i = 0; i < data->count; ++i) {
        size_t cluster = (size_t)(next_random(&corpus_seed) >> 32) % BENCH_CLUSTERS;
        data->ids[i]   = (uint64_t)i + 1;
        data->tags[i]  = i % 20 == 0 ? 1U : 0U;
        for (size_t d = 0; d < dimensions; ++d) {
            data->vectors[i * dimensions + d] =
                centers[cluster * dimensions + d] + 0.65f * noise(&corpus_seed);
        }
    }
    for (size_t i = 0; i < query_count; ++i) {
        size_t cluster = (size_t)(next_random(&query_seed) >> 32) % BENCH_CLUSTERS;
        for (size_t d = 0; d < dimensions; ++d) {
            (*queries)[i * dimensions + d] =
                centers[cluster * dimensions + d] + 0.65f * noise(&query_seed);
        }
    }
    free(centers);
    return 0;
}

/* #endregion Deterministic Data */
/* #region Measurement */

static int monotonic_time(double *seconds)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        fprintf(stderr, "benchmark: monotonic clock failed: %s\n", strerror(errno));
        return 1;
    }
    *seconds = (double)now.tv_sec + (double)now.tv_nsec / 1000000000.0;
    return 0;
}

static int compare_latency(const void *left, const void *right)
{
    double a = *(const double *)left;
    double b = *(const double *)right;
    return (a > b) - (a < b);
}

static double percentile(const double *sorted, size_t count, size_t percent)
{
    size_t rank = (count * percent + 99) / 100;
    return sorted[rank - 1];
}

static int check_hits(
    const VdbData *data,
    const VdbHit *hits,
    size_t count,
    const uint32_t *tag
)
{
    if (count == SIZE_MAX || count > BENCH_K) {
        fprintf(stderr, "benchmark: search failed or returned an invalid hit count\n");
        return 1;
    }
    for (size_t i = 0; i < count; ++i) {
        if (hits[i].id == 0 || hits[i].id > data->count ||
            !isfinite(hits[i].distance) || hits[i].distance < 0.0 ||
            (tag && data->tags[hits[i].id - 1] != *tag)) {
            fprintf(stderr, "benchmark: search returned an invalid or ineligible hit\n");
            return 1;
        }
        for (size_t j = 0; j < i; ++j) {
            if (hits[j].id == hits[i].id) {
                fprintf(stderr, "benchmark: search returned a duplicate ID\n");
                return 1;
            }
        }
    }
    return 0;
}

static double recall(const VdbHit *truth, size_t truth_count, const VdbHit *found, size_t found_count)
{
    size_t matches = 0;
    for (size_t i = 0; i < found_count; ++i) {
        for (size_t j = 0; j < truth_count; ++j) {
            if (found[i].id == truth[j].id) {
                ++matches;
                break;
            }
        }
    }
    return (double)matches / (double)truth_count;
}

static void report(
    const char *scenario,
    const char *method,
    size_t ef,
    double mean_recall,
    double mean_hits,
    double *latencies,
    size_t count
)
{
    qsort(latencies, count, sizeof(*latencies), compare_latency);
    printf(
        "%-8s %-6s %5zu %9.5f %9.2f %12.3f %12.3f\n",
        scenario,
        method,
        ef,
        mean_recall,
        mean_hits,
        percentile(latencies, count, 50),
        percentile(latencies, count, 95)
    );
}

static int measure_case(
    const VdbData *data,
    const VdbGraph *graph,
    const float *queries,
    size_t query_count,
    const uint32_t *tag,
    const char *scenario
)
{
    const size_t breadths[] = {10, 32, 64, 128, 256};
    VdbHit *truth          = malloc(query_count * BENCH_K * sizeof(*truth));
    double *latencies      = malloc(query_count * sizeof(*latencies));
    size_t eligible        = 0;
    size_t warmups         = query_count < 10 ? query_count : 10;
    int result             = 1;

    if (!truth || !latencies) {
        fprintf(stderr, "benchmark: unable to allocate measurement buffers\n");
        goto cleanup;
    }
    for (size_t i = 0; i < data->count; ++i) {
        eligible += !tag || data->tags[i] == *tag;
    }
    size_t expected = eligible < BENCH_K ? eligible : BENCH_K;
    if (expected == 0) {
        fprintf(stderr, "benchmark: selected filter has no eligible points\n");
        goto cleanup;
    }
    printf("# %s: eligible=%zu; target=min(10,eligible)=%zu\n", scenario, eligible, expected);

    for (size_t i = 0; i < warmups; ++i) {
        VdbHit hits[BENCH_K];
        size_t count = vdb_exact(data, queries + i * data->dimensions, BENCH_K, tag, hits);
        if (check_hits(data, hits, count, tag) || count != expected) {
            fprintf(stderr, "benchmark: exact warmup did not return the expected neighbors\n");
            goto cleanup;
        }
    }
    for (size_t i = 0; i < query_count; ++i) {
        double start;
        double end;
        if (monotonic_time(&start)) {
            goto cleanup;
        }
        size_t count = vdb_exact(
            data,
            queries + i * data->dimensions,
            BENCH_K,
            tag,
            truth + i * BENCH_K
        );
        if (monotonic_time(&end)) {
            goto cleanup;
        }
        if (check_hits(data, truth + i * BENCH_K, count, tag) || count != expected) {
            fprintf(stderr, "benchmark: exact search did not return the expected neighbors\n");
            goto cleanup;
        }
        latencies[i] = (end - start) * 1000000.0;
    }
    report(scenario, "exact", 0, 1.0, (double)expected, latencies, query_count);

    size_t previous_ef = 0;
    for (size_t b = 0; b < sizeof(breadths) / sizeof(breadths[0]); ++b) {
        size_t ef          = breadths[b] < data->count ? breadths[b] : data->count;
        double recall_sum  = 0.0;
        double returned    = 0.0;
        if (ef == previous_ef) {
            continue;
        }
        previous_ef = ef;
        for (size_t i = 0; i < warmups; ++i) {
            VdbHit hits[BENCH_K];
            size_t count = vdb_graph_search(
                graph,
                queries + i * data->dimensions,
                BENCH_K,
                ef,
                tag,
                hits
            );
            if (check_hits(data, hits, count, tag)) {
                goto cleanup;
            }
        }
        for (size_t i = 0; i < query_count; ++i) {
            VdbHit hits[BENCH_K];
            double start;
            double end;
            if (monotonic_time(&start)) {
                goto cleanup;
            }
            size_t count = vdb_graph_search(
                graph,
                queries + i * data->dimensions,
                BENCH_K,
                ef,
                tag,
                hits
            );
            if (monotonic_time(&end)) {
                goto cleanup;
            }
            if (check_hits(data, hits, count, tag)) {
                goto cleanup;
            }
            latencies[i] = (end - start) * 1000000.0;
            recall_sum += recall(truth + i * BENCH_K, expected, hits, count);
            returned   += (double)count;
        }
        report(
            scenario,
            "graph",
            ef,
            recall_sum / (double)query_count,
            returned / (double)query_count,
            latencies,
            query_count
        );
    }
    result = 0;

cleanup:
    free(truth);
    free(latencies);
    return result;
}

/* #endregion Measurement */

int vdb_benchmark(size_t count, size_t query_count, size_t dimensions)
{
    const size_t max_exact_work = 200000000;
    VdbData data               = {0};
    VdbGraph *graph            = NULL;
    float *queries             = NULL;
    uint32_t rare_tag          = 1;
    int result                 = 1;

    if (count < BENCH_K || count > BENCH_MAX_COUNT || query_count == 0 ||
        query_count > BENCH_MAX_QUERIES || dimensions == 0 || dimensions > BENCH_MAX_DIMS ||
        count > max_exact_work / query_count / dimensions) {
        fprintf(
            stderr,
            "benchmark: require 10..50000 points, 1..1000 queries, 1..256 dimensions, "
            "and points*queries*dimensions <= 200000000\n"
        );
        return 1;
    }
    data.count      = count;
    data.dimensions = dimensions;
    if (make_data(&data, &queries, query_count)) {
        goto cleanup;
    }
    graph = vdb_graph_build(&data);
    if (!graph) {
        fprintf(stderr, "benchmark: graph construction failed\n");
        goto cleanup;
    }

    printf("# Deterministic synthetic clustered float32 corpus: points=%zu queries=%zu dimensions=%zu\n",
        count, query_count, dimensions);
    printf("# 16 shared centers; corpus/query noise sampled independently with separate fixed seeds.\n");
    printf("# One in twenty corpus rows carries the rare tag. Queries are independent of tags.\n");
    printf("# Ground truth: exact squared L2 over the same eligible corpus and identical queries.\n");
    printf("# Recall: mean exact top-k ID intersection / min(10,eligible); missing hits count as misses.\n");
    printf("# Search-call latency in microseconds; nearest-rank percentiles; monotonic wall clock.\n");
    printf("# Single-threaded warm process; first up to 10 queries warm each method before measurement.\n");
    printf("# Timings include per-query search allocations, exclude data generation, build and all file I/O.\n");
    printf("# Measurement scope is one synthetic corpus in a warm, single-threaded process.\n");
    printf("%-8s %-6s %5s %9s %9s %12s %12s\n",
        "case", "method", "ef", "recall@10", "mean_hits", "p50_us", "p95_us");
    if (measure_case(&data, graph, queries, query_count, NULL, "all") ||
        measure_case(&data, graph, queries, query_count, &rare_tag, "rare")) {
        goto cleanup;
    }
    result = 0;

cleanup:
    if (graph) {
        vdb_graph_free(graph);
    }
    free(data.ids);
    free(data.tags);
    free(data.vectors);
    free(queries);
    return result;
}
