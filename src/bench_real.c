#include "vdb.h"

#include <errno.h>
#include <float.h>
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>

enum {
    REAL_K           = 10,
    REAL_FIXED_EF    = 128,
    REAL_MAX_COUNT   = 250000,
    REAL_MAX_QUERIES = 10000
};

typedef struct {
    VdbData data;
    float *values;
    const float *calibration;
    const float *evaluation;
    size_t calibration_count;
    size_t evaluation_count;
    uint64_t fingerprint;
} EmbeddingInput;

typedef struct {
    uint64_t hash;
    size_t row;
} RankedRow;

typedef struct {
    unsigned requested_percent;
    size_t eligible;
    size_t bucket;
} FilterCase;

typedef struct {
    const VdbData *data;
    const VdbGraph *graph;
    const float *queries;
    const VdbHit *truth;
    const uint32_t *tag;
    const size_t *rows;
    size_t query_count;
    size_t eligible;
} SearchCase;

typedef struct {
    double recall;
    double mean_hits;
    double p50_us;
    double p95_us;
    size_t fallback_count;
} Measurement;

/* #region Input And Filter Construction */

static bool read_u32(FILE *file, uint32_t *value)
{
    unsigned char bytes[4];
    if (fread(bytes, 1, sizeof(bytes), file) != sizeof(bytes)) {
        return false;
    }
    *value = (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8 |
             (uint32_t)bytes[2] << 16 | (uint32_t)bytes[3] << 24;
    return true;
}

static bool load_embeddings(const char *path, EmbeddingInput *input)
{
    const unsigned char expected_magic[8] = {'V', 'D', 'B', 'E', 'M', 'B', '1', 0};
    const size_t maximum_bytes           = 512U * 1024U * 1024U;
    unsigned char magic[8];
    uint32_t dimensions;
    uint32_t count;
    uint32_t calibration_count;
    uint32_t evaluation_count;
    FILE *file = fopen(path, "rb");
    if (!file) {
        fprintf(stderr, "embedding benchmark: cannot open %s: %s\n", path, strerror(errno));
        return false;
    }
    bool success = false;
    if (sizeof(float) != 4 || FLT_RADIX != 2 || FLT_MANT_DIG != 24 || FLT_MAX_EXP != 128) {
        fprintf(stderr, "embedding benchmark: IEEE binary32 float support is required\n");
        goto cleanup;
    }
    if (fread(magic, 1, sizeof(magic), file) != sizeof(magic) ||
        memcmp(magic, expected_magic, sizeof(magic)) != 0 ||
        !read_u32(file, &dimensions) || !read_u32(file, &count) ||
        !read_u32(file, &calibration_count) || !read_u32(file, &evaluation_count)) {
        fprintf(stderr, "embedding benchmark: invalid or truncated VDBEMB1 header\n");
        goto cleanup;
    }
    if (dimensions == 0 || dimensions > VDB_MAX_DIMENSIONS ||
        count < REAL_K || count > REAL_MAX_COUNT ||
        calibration_count == 0 || calibration_count > REAL_MAX_QUERIES ||
        evaluation_count == 0 || evaluation_count > REAL_MAX_QUERIES) {
        fprintf(stderr,
            "embedding benchmark: require 10..250000 corpus rows, 1..10000 rows in each "
            "query split, and 1..%u dimensions\n", VDB_MAX_DIMENSIONS);
        goto cleanup;
    }
    size_t rows = (size_t)count + calibration_count + evaluation_count;
    if (rows > maximum_bytes / sizeof(float) / dimensions ||
        (uint64_t)count * dimensions * ((uint64_t)calibration_count + evaluation_count) >
            UINT64_C(20000000000)) {
        fprintf(stderr,
            "embedding benchmark: vector payload exceeds 512 MiB or exact-work "
            "budget exceeds 20000000000 components; reduce the corpus or query splits\n");
        goto cleanup;
    }
    size_t values = rows * dimensions;
    input->values    = malloc(values * sizeof(*input->values));
    input->data.ids  = malloc((size_t)count * sizeof(*input->data.ids));
    input->data.tags = calloc(count, sizeof(*input->data.tags));
    if (!input->values || !input->data.ids || !input->data.tags) {
        fprintf(stderr, "embedding benchmark: cannot allocate embedding input\n");
        goto cleanup;
    }
    if (fread(input->values, sizeof(float), values, file) != values) {
        fprintf(stderr, "embedding benchmark: truncated embedding payload\n");
        goto cleanup;
    }
    uint64_t fingerprint = UINT64_C(14695981039346656037);
    for (size_t i = 0; i < values; ++i) {
        unsigned char *bytes = (unsigned char *)&input->values[i];
        uint32_t bits        = (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8 |
                               (uint32_t)bytes[2] << 16 | (uint32_t)bytes[3] << 24;
        for (size_t b = 0; b < 4; ++b) {
            fingerprint ^= bytes[b];
            fingerprint *= UINT64_C(1099511628211);
        }
        memcpy(&input->values[i], &bits, sizeof(bits));
        if (!isfinite(input->values[i])) {
            fprintf(stderr, "embedding benchmark: embedding payload contains a nonfinite value\n");
            goto cleanup;
        }
    }
    if (fgetc(file) != EOF || ferror(file)) {
        fprintf(stderr, "embedding benchmark: trailing data or error reading embedding input\n");
        goto cleanup;
    }
    input->data.dimensions    = dimensions;
    input->data.count         = count;
    input->data.vectors       = input->values;
    input->calibration_count  = calibration_count;
    input->evaluation_count   = evaluation_count;
    input->calibration        = input->values + (size_t)count * dimensions;
    input->evaluation         = input->calibration + (size_t)calibration_count * dimensions;
    input->fingerprint        = fingerprint;
    for (size_t i = 0; i < count; ++i) {
        input->data.ids[i] = (uint64_t)i + 1;
    }
    success = true;

cleanup:
    if (fclose(file) != 0) {
        fprintf(stderr, "embedding benchmark: closing input failed: %s\n", strerror(errno));
        success = false;
    }
    return success;
}

static uint64_t row_hash(uint64_t id)
{
    uint64_t hash = id + UINT64_C(0x9e3779b97f4a7c15);
    hash = (hash ^ (hash >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
    hash = (hash ^ (hash >> 27)) * UINT64_C(0x94d049bb133111eb);
    return hash ^ (hash >> 31);
}

static int compare_rank(const void *left, const void *right)
{
    const RankedRow *a = left;
    const RankedRow *b = right;
    if (a->hash != b->hash) {
        return (a->hash > b->hash) - (a->hash < b->hash);
    }
    return (a->row > b->row) - (a->row < b->row);
}

static int compare_row(const void *left, const void *right)
{
    size_t a = *(const size_t *)left;
    size_t b = *(const size_t *)right;
    return (a > b) - (a < b);
}

static const uint32_t *set_filter(
    VdbData *data,
    const RankedRow *ranking,
    size_t *rows,
    size_t eligible
)
{
    static const uint32_t selected_tag = 1;
    memset(data->tags, 0, data->count * sizeof(*data->tags));
    for (size_t i = 0; i < eligible; ++i) {
        rows[i]                    = ranking[i].row;
        data->tags[ranking[i].row] = selected_tag;
    }
    qsort(rows, eligible, sizeof(*rows), compare_row);
    return eligible == data->count ? NULL : &selected_tag;
}

static bool policy_path_is_available(const char *embeddings, const char *policy_out)
{
    if (!policy_out) {
        return true;
    }
    struct stat input;
    struct stat output;
    if (stat(embeddings, &input) != 0) {
        fprintf(stderr, "embedding benchmark: cannot stat input: %s\n", strerror(errno));
        return false;
    }
    if (stat(policy_out, &output) == 0) {
        if (input.st_dev == output.st_dev && input.st_ino == output.st_ino) {
            fprintf(stderr, "embedding benchmark: policy output must not overwrite embedding input\n");
            return false;
        }
        fprintf(stderr, "embedding benchmark: policy output already exists; choose a new path\n");
        return false;
    } else if (errno != ENOENT) {
        fprintf(stderr, "embedding benchmark: cannot inspect policy output: %s\n", strerror(errno));
        return false;
    }
    if (lstat(policy_out, &output) == 0) {
        fprintf(stderr, "embedding benchmark: policy output already exists; choose a new path\n");
        return false;
    }
    if (errno != ENOENT) {
        fprintf(stderr, "embedding benchmark: cannot inspect policy output: %s\n", strerror(errno));
        return false;
    }
    return true;
}

/* #endregion Input And Filter Construction */
/* #region Search Measurements */

static bool clock_seconds(double *seconds)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        fprintf(stderr, "embedding benchmark: monotonic clock failed: %s\n", strerror(errno));
        return false;
    }
    *seconds = (double)now.tv_sec + (double)now.tv_nsec / 1000000000.0;
    return true;
}

static int compare_double(const void *left, const void *right)
{
    double a = *(const double *)left;
    double b = *(const double *)right;
    return (a > b) - (a < b);
}

static bool valid_hits(const SearchCase *run, const VdbHit *hits, size_t count)
{
    if (count == SIZE_MAX || count > REAL_K) {
        fprintf(stderr, "embedding benchmark: search failed or returned an invalid hit count\n");
        return false;
    }
    for (size_t i = 0; i < count; ++i) {
        if (hits[i].id == 0 || hits[i].id > run->data->count ||
            !isfinite(hits[i].distance) || hits[i].distance < 0.0 ||
            (run->tag && run->data->tags[hits[i].id - 1] != *run->tag)) {
            fprintf(stderr, "embedding benchmark: search returned an invalid or ineligible hit\n");
            return false;
        }
        for (size_t j = 0; j < i; ++j) {
            if (hits[j].id == hits[i].id) {
                fprintf(stderr, "embedding benchmark: search returned a duplicate ID\n");
                return false;
            }
        }
    }
    return true;
}

static double hit_recall(
    const VdbHit *truth,
    size_t expected,
    const VdbHit *hits,
    size_t count
)
{
    size_t matches = 0;
    for (size_t i = 0; i < count; ++i) {
        for (size_t j = 0; j < expected; ++j) {
            if (hits[i].id == truth[j].id) {
                ++matches;
                break;
            }
        }
    }
    return (double)matches / (double)expected;
}

static bool make_oracle(SearchCase *run, VdbHit *truth)
{
    size_t expected = run->eligible < REAL_K ? run->eligible : REAL_K;
    for (size_t i = 0; i < run->query_count; ++i) {
        size_t found = vdb_exact(
            run->data,
            run->queries + i * run->data->dimensions,
            REAL_K,
            run->tag,
            truth + i * REAL_K
        );
        if (!valid_hits(run, truth + i * REAL_K, found) || found != expected) {
            fprintf(stderr, "embedding benchmark: full-scan oracle did not return eligible top-k\n");
            return false;
        }
    }
    run->truth = truth;
    return true;
}

static size_t run_search(
    const SearchCase *run,
    const float *query,
    bool raw_graph,
    size_t ef,
    VdbHit *hits,
    bool *fallback
)
{
    *fallback = false;
    if (raw_graph) {
        return vdb_graph_search(run->graph, query, REAL_K, ef, run->tag, hits);
    }
    return vdb_plan_search(
        run->data,
        run->graph,
        query,
        REAL_K,
        run->tag,
        run->rows,
        run->eligible,
        ef,
        hits,
        fallback
    );
}

static bool measure(
    const SearchCase *run,
    bool raw_graph,
    size_t ef,
    Measurement *measurement
)
{
    double *latencies = malloc(run->query_count * sizeof(*latencies));
    size_t expected   = run->eligible < REAL_K ? run->eligible : REAL_K;
    size_t warmups    = run->query_count < 8 ? run->query_count : 8;
    bool success      = false;
    if (!latencies) {
        fprintf(stderr, "embedding benchmark: cannot allocate latency samples\n");
        return false;
    }
    *measurement = (Measurement){0};
    for (size_t i = 0; i < warmups; ++i) {
        VdbHit hits[REAL_K];
        bool fallback;
        size_t found = run_search(
            run,
            run->queries + i * run->data->dimensions,
            raw_graph,
            ef,
            hits,
            &fallback
        );
        if (!valid_hits(run, hits, found)) {
            goto cleanup;
        }
    }
    for (size_t i = 0; i < run->query_count; ++i) {
        VdbHit hits[REAL_K];
        bool fallback;
        double start;
        double end;
        if (!clock_seconds(&start)) {
            goto cleanup;
        }
        size_t found = run_search(
            run,
            run->queries + i * run->data->dimensions,
            raw_graph,
            ef,
            hits,
            &fallback
        );
        if (!clock_seconds(&end)) {
            goto cleanup;
        }
        if (!valid_hits(run, hits, found)) {
            goto cleanup;
        }
        double recall = hit_recall(run->truth + i * REAL_K, expected, hits, found);
        if (!raw_graph && ef == 0 && (found != expected || recall != 1.0)) {
            fprintf(stderr, "embedding benchmark: row-aware exact disagrees with full-scan oracle\n");
            goto cleanup;
        }
        latencies[i] = (end - start) * 1000000.0;
        measurement->recall         += recall;
        measurement->mean_hits      += (double)found;
        measurement->fallback_count += fallback;
    }
    qsort(latencies, run->query_count, sizeof(*latencies), compare_double);
    measurement->recall    /= (double)run->query_count;
    measurement->mean_hits /= (double)run->query_count;
    measurement->p50_us     = latencies[(run->query_count * 50 + 99) / 100 - 1];
    measurement->p95_us     = latencies[(run->query_count * 95 + 99) / 100 - 1];
    success = true;

cleanup:
    free(latencies);
    return success;
}

static bool measure_calibration(
    const SearchCase *run,
    bool raw_graph,
    size_t ef,
    bool guarded,
    Measurement *representative,
    double *minimum_recall
)
{
    Measurement passes[3];
    size_t order[3] = {0, 1, 2};
    size_t count    = guarded ? 3 : 1;
    *minimum_recall = 1.0;
    for (size_t i = 0; i < count; ++i) {
        if (!measure(run, raw_graph, ef, &passes[i])) {
            return false;
        }
        if (passes[i].recall < *minimum_recall) {
            *minimum_recall = passes[i].recall;
        }
    }
    for (size_t i = 1; i < count; ++i) {
        size_t current = order[i];
        size_t j       = i;
        while (j > 0 && passes[order[j - 1]].p95_us > passes[current].p95_us) {
            order[j] = order[j - 1];
            --j;
        }
        order[j] = current;
    }
    *representative = passes[order[count / 2]];
    return true;
}

static void report(
    const char *split,
    const FilterCase *filter,
    const SearchCase *run,
    const char *method,
    size_t ef,
    const Measurement *measurement
)
{
    const char *route = "graph";
    if (ef == 0) {
        route = "exact";
    } else if (measurement->fallback_count == run->query_count) {
        route = "exact-fallback";
    } else if (measurement->fallback_count != 0) {
        route = "mixed";
    }
    printf(
        "%s,%u,%zu,%.8f,%u,%zu,%s,%s,%zu,%.8f,%.4f,%.3f,%.3f,%zu\n",
        split,
        filter->requested_percent,
        filter->eligible,
        (double)filter->eligible / (double)run->data->count,
        vdb_plan_percentages[filter->bucket],
        run->query_count,
        method,
        route,
        ef,
        measurement->recall,
        measurement->mean_hits,
        measurement->p50_us,
        measurement->p95_us,
        measurement->fallback_count
    );
}

static bool calibrate(
    SearchCase *run,
    const FilterCase *filter,
    VdbPlanPolicy *policy,
    bool guarded
)
{
    const size_t breadths[] = {16, 32, 64, 128, 256, 512};
    double required_recall  = policy->target_recall + (guarded ? 0.02 : 0.0);
    double minimum_recall;
    Measurement exact;
    if (!measure_calibration(run, false, 0, guarded, &exact, &minimum_recall)) {
        return false;
    }
    report("calibration", filter, run, "exact", 0, &exact);
    Measurement best = exact;
    size_t best_ef   = 0;
    size_t previous  = 0;
    for (size_t i = 0; i < sizeof(breadths) / sizeof(*breadths); ++i) {
        size_t ef = breadths[i] < run->data->count ? breadths[i] : run->data->count;
        if (ef == previous) {
            continue;
        }
        previous = ef;
        Measurement raw;
        Measurement candidate;
        if (!measure_calibration(run, true, ef, guarded, &raw, &minimum_recall) ||
            !measure_calibration(run, false, ef, guarded, &candidate, &minimum_recall)) {
            return false;
        }
        report("calibration", filter, run, "raw_graph", ef, &raw);
        report("calibration", filter, run, "candidate", ef, &candidate);
        if (run->eligible >= REAL_K && minimum_recall + 1e-12 >= required_recall &&
            candidate.p95_us < best.p95_us) {
            best    = candidate;
            best_ef = ef;
        }
    }
    policy->ef_by_bucket[filter->bucket] = best_ef;
    report("calibration", filter, run, "selected", best_ef, &best);
    return true;
}

static bool evaluate(
    SearchCase *run,
    const FilterCase *filter,
    const VdbPlanPolicy *policy,
    const VdbPlanPolicy *baseline
)
{
    Measurement exact;
    Measurement fixed;
    Measurement planner;
    size_t fixed_ef = run->data->count < REAL_FIXED_EF ? run->data->count : REAL_FIXED_EF;
    size_t plan_ef  = vdb_plan_ef(policy, run->data, REAL_K, run->eligible);
    if (!measure(run, false, 0, &exact) || !measure(run, true, fixed_ef, &fixed) ||
        !measure(run, false, plan_ef, &planner)) {
        return false;
    }
    report("evaluation", filter, run, "exact", 0, &exact);
    report("evaluation", filter, run, "fixed_graph", fixed_ef, &fixed);
    report("evaluation", filter, run, "planner", plan_ef, &planner);
    if (baseline) {
        Measurement previous;
        size_t baseline_ef = vdb_plan_ef(baseline, run->data, REAL_K, run->eligible);
        if (!measure(run, false, baseline_ef, &previous)) {
            return false;
        }
        report("evaluation", filter, run, "baseline_planner", baseline_ef, &previous);
    }
    return true;
}

/* #endregion Search Measurements */

static int benchmark_embeddings(
    const char *embeddings,
    const char *policy_out,
    const char *baseline_policy,
    bool guarded
)
{
    EmbeddingInput input = {0};
    VdbPlanPolicy policy = {0};
    VdbPlanPolicy baseline = {0};
    VdbGraph *graph      = NULL;
    RankedRow *ranking   = NULL;
    size_t *rows         = NULL;
    VdbHit *truth        = NULL;
    int result           = 1;
    if (!embeddings || !policy_path_is_available(embeddings, policy_out) ||
        !load_embeddings(embeddings, &input)) {
        if (!embeddings) {
            fprintf(stderr, "embedding benchmark: an embedding input path is required\n");
        }
        goto cleanup;
    }
    if (baseline_policy && !vdb_plan_load(baseline_policy, &baseline)) {
        fprintf(stderr, "embedding benchmark: cannot load baseline policy\n");
        goto cleanup;
    }
    if (baseline_policy && (baseline.k != REAL_K || baseline.count != input.data.count ||
                            baseline.dimensions != input.data.dimensions)) {
        fprintf(stderr,
            "embedding benchmark: baseline policy must match k=%u, corpus=%zu, dimensions=%zu\n",
            REAL_K, input.data.count, input.data.dimensions);
        goto cleanup;
    }
    size_t maximum_queries = input.calibration_count > input.evaluation_count ?
                             input.calibration_count : input.evaluation_count;
    ranking = malloc(input.data.count * sizeof(*ranking));
    rows    = malloc(input.data.count * sizeof(*rows));
    truth   = malloc(maximum_queries * REAL_K * sizeof(*truth));
    if (!ranking || !rows || !truth) {
        fprintf(stderr, "embedding benchmark: cannot allocate ranking and oracle buffers\n");
        goto cleanup;
    }
    for (size_t i = 0; i < input.data.count; ++i) {
        ranking[i].hash = row_hash(input.data.ids[i]);
        ranking[i].row  = i;
    }
    qsort(ranking, input.data.count, sizeof(*ranking), compare_rank);

    FilterCase cases[VDB_PLAN_BUCKETS];
    size_t case_count = 0;
    for (size_t i = 0; i < VDB_PLAN_BUCKETS; ++i) {
        size_t eligible = vdb_plan_min_eligible(i, input.data.count);
        size_t bucket   = vdb_plan_bucket(eligible, input.data.count);
        if (eligible == 0 || eligible > input.data.count || bucket >= VDB_PLAN_BUCKETS) {
            fprintf(stderr, "embedding benchmark: invalid planner bucket boundary\n");
            goto cleanup;
        }
        if (case_count && cases[case_count - 1].eligible == eligible) {
            continue;
        }
        cases[case_count++] = (FilterCase){vdb_plan_percentages[i], eligible, bucket};
    }
    double build_start;
    double build_end;
    if (!clock_seconds(&build_start)) {
        goto cleanup;
    }
    graph = vdb_graph_build(&input.data);
    if (!clock_seconds(&build_end)) {
        goto cleanup;
    }
    if (!graph) {
        fprintf(stderr, "embedding benchmark: graph construction failed\n");
        goto cleanup;
    }
    policy.k             = REAL_K;
    policy.count         = input.data.count;
    policy.dimensions    = input.data.dimensions;
    policy.target_recall = 0.95;

    fprintf(stderr,
        "Embedding benchmark: corpus=%zu dimensions=%zu calibration=%zu evaluation=%zu "
        "payload_fnv1a64=%016" PRIx64 " graph_build_seconds=%.6f\n",
        input.data.count, input.data.dimensions, input.calibration_count,
        input.evaluation_count, input.fingerprint, build_end - build_start);
    fprintf(stderr,
        "Squared L2; k=10; recall uses exact top-k ID intersection / min(10,eligible). "
        "Filter sets are nested SplitMix64 ranks of row IDs, not semantic metadata.\n"
        "Calibration/evaluation are separate supplied sections; source-row separation "
        "and real-embedding provenance must be established by input preparation.\n"
        "Warm-process, single-thread search-call times include allocations and planner "
        "fallback, but exclude loading, graph build, filter materialization and full-scan oracle work.\n"
        "Per-pass quantiles use nearest rank after up to 8 warmup queries. "
        "Raw fixed graph ef=128 is capped only by corpus size and has no exact fallback.\n"
        "The policy is frozen before evaluation; input shape alone does not identify "
        "a corpus or establish transfer to another query distribution.\n");
    if (guarded) {
        fprintf(stderr,
            "Guarded calibration: three passes per method; each candidate pass must meet "
            "mean recall >=0.97 (target 0.95 plus fixed 0.02 buffer). Minimize the median "
            "of three p95 values against exact's median-of-three; exact wins ties.\n"
            "Calibration CSV rows report the actual pass with median p95, including its "
            "p50/recall/fallback count. Holdout rows are one pass. This is not a "
            "held-out recall or latency guarantee.\n");
    } else {
        fprintf(stderr,
            "Normal calibration and holdout use one timed pass. Policy minimizes measured "
            "calibration p95 subject to mean recall >=0.95; exact wins ties. This is not a "
            "held-out recall or latency guarantee.\n");
    }
    if (baseline_policy) {
        fprintf(stderr,
            "The frozen baseline policy is measured as baseline_planner on the same "
            "evaluation queries and filters; its values are not used for calibration.\n");
    }
    if (input.calibration_count < 100 || input.evaluation_count < 100) {
        fprintf(stderr,
            "Small query split: p95 and recall estimates are exploratory; repeat with "
            "more held-out queries before making performance claims.\n");
    }
    printf("split,requested_percent,eligible,eligible_fraction,bucket_percent,queries,"
           "method,route,ef,recall_at_10,mean_hits,p50_us,p95_us,fallback_queries\n");
    for (size_t stage = 0; stage < 2; ++stage) {
        for (size_t i = 0; i < case_count; ++i) {
            SearchCase run = {
                .data        = &input.data,
                .graph       = graph,
                .queries     = stage == 0 ? input.calibration : input.evaluation,
                .truth       = truth,
                .tag         = set_filter(&input.data, ranking, rows, cases[i].eligible),
                .rows        = rows,
                .query_count = stage == 0 ? input.calibration_count : input.evaluation_count,
                .eligible    = cases[i].eligible
            };
            if (!make_oracle(&run, truth)) {
                goto cleanup;
            }
            if (stage == 0 ? !calibrate(&run, &cases[i], &policy, guarded) :
                             !evaluate(&run, &cases[i], &policy,
                                       baseline_policy ? &baseline : NULL)) {
                goto cleanup;
            }
        }
    }
    if (fflush(stdout) != 0 || ferror(stdout)) {
        fprintf(stderr, "embedding benchmark: writing CSV output failed: %s\n", strerror(errno));
        goto cleanup;
    }
    if (policy_out && !vdb_plan_save(policy_out, &policy)) {
        fprintf(stderr, "embedding benchmark: policy save failed\n");
        goto cleanup;
    }
    result = 0;

cleanup:
    if (graph) {
        vdb_graph_free(graph);
    }
    free(truth);
    free(rows);
    free(ranking);
    free(input.data.ids);
    free(input.data.tags);
    free(input.values);
    return result;
}

int vdb_benchmark_embeddings(const char *embeddings, const char *policy_out)
{
    return benchmark_embeddings(embeddings, policy_out, NULL, false);
}

int vdb_benchmark_embeddings_guarded(
    const char *embeddings,
    const char *policy_out,
    const char *baseline_policy
)
{
    return benchmark_embeddings(embeddings, policy_out, baseline_policy, true);
}
