#include "vdb.h"
#include "platform.h"

#include <ctype.h>
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

const unsigned vdb_plan_percentages[VDB_PLAN_BUCKETS] = {1, 5, 10, 20, 35, 50, 75, 100};

size_t vdb_plan_min_eligible(size_t bucket, size_t count)
{
    unsigned percentage = vdb_plan_percentages[bucket];
    return (count / 100) * percentage + ((count % 100) * percentage + 99) / 100;
}

size_t vdb_plan_bucket(size_t eligible, size_t count)
{
    if (eligible == 0 || eligible > count) {
        return VDB_PLAN_BUCKETS;
    }
    for (size_t i = VDB_PLAN_BUCKETS; i > 0; --i) {
        if (eligible >= vdb_plan_min_eligible(i - 1, count)) {
            return i - 1;
        }
    }
    return VDB_PLAN_BUCKETS;
}

size_t vdb_plan_ef(const VdbPlanPolicy *policy, const VdbData *data,
                   size_t k, size_t eligible)
{
    if (k == 0 || k > eligible || k != policy->k || data->count != policy->count ||
        data->dimensions != policy->dimensions) {
        return 0;
    }
    size_t bucket = vdb_plan_bucket(eligible, data->count);
    return bucket == VDB_PLAN_BUCKETS ? 0 : policy->ef_by_bucket[bucket];
}

size_t vdb_plan_search(const VdbData *data, const VdbGraph *graph,
                       const float *query, size_t k, const uint32_t *tag,
                       const size_t *rows, size_t eligible, size_t ef,
                       VdbHit *out, bool *fallback)
{
    return vdb_plan_search_with_workspace(data, graph, NULL, query, k, tag, rows,
                                          eligible, ef, out, fallback);
}

size_t vdb_plan_search_with_workspace(const VdbData *data, const VdbGraph *graph,
                                     VdbSearchWorkspace *workspace, const float *query, size_t k,
                                     const uint32_t *tag, const size_t *rows, size_t eligible,
                                     size_t ef, VdbHit *out, bool *fallback)
{
    if (fallback != NULL) {
        *fallback = false;
    }
    if (ef != 0) {
        size_t expected = k < eligible ? k : eligible;
        size_t found = vdb_graph_search_with_workspace(graph, workspace, query, k, ef, tag, out);
        if (found == SIZE_MAX || found == expected) {
            return found;
        }
        if (fallback != NULL) {
            *fallback = true;
        }
    }
    if (tag == NULL) {
        return vdb_exact(data, query, k, NULL, out);
    }
    return vdb_exact_rows(data, query, k, rows, eligible, out);
}

static bool policy_valid(const VdbPlanPolicy *policy)
{
    if (policy->k == 0 || policy->k > policy->count || policy->dimensions == 0 ||
        policy->dimensions > VDB_MAX_DIMENSIONS ||
        !(policy->target_recall > 0.0 && policy->target_recall <= 1.0)) {
        return false;
    }
    for (size_t i = 0; i < VDB_PLAN_BUCKETS; ++i) {
        size_t ef = policy->ef_by_bucket[i];
        if (ef != 0 && (ef < policy->k || ef > policy->count)) {
            return false;
        }
    }
    return true;
}

enum { POLICY_TOKEN_BYTES = 64 };

static bool read_token(FILE *file, char token[POLICY_TOKEN_BYTES])
{
    int next;
    do {
        next = fgetc(file);
    } while (next != EOF && isspace((unsigned char)next));
    if (next == EOF) {
        return false;
    }

    size_t size = 0;
    do {
        if (size == POLICY_TOKEN_BYTES - 1 || next == '\0') {
            return false;
        }
        token[size++] = (char)next;
        next = fgetc(file);
    } while (next != EOF && !isspace((unsigned char)next));
    token[size] = '\0';
    return !ferror(file);
}

static bool read_size(FILE *file, size_t *out)
{
    char token[POLICY_TOKEN_BYTES];
    if (!read_token(file, token) || strspn(token, "0123456789") != strlen(token)) {
        return false;
    }
    errno = 0;
    uintmax_t value = strtoumax(token, NULL, 10);
    if (errno == ERANGE || value > SIZE_MAX) {
        return false;
    }
    *out = (size_t)value;
    return true;
}

bool vdb_plan_load(const char *path, VdbPlanPolicy *policy)
{
    FILE *file = vdb_fopen(path, "r");
    if (file == NULL) {
        perror("Open planner policy");
        return false;
    }
    VdbPlanPolicy loaded = {0};
    char version[POLICY_TOKEN_BYTES];
    char recall[POLICY_TOKEN_BYTES];
    bool ok = read_token(file, version) && strcmp(version, "VDBPLAN1") == 0 &&
        read_size(file, &loaded.count) && read_size(file, &loaded.dimensions) &&
        read_size(file, &loaded.k) && read_token(file, recall);
    if (ok) {
        char *end;
        loaded.target_recall = strtod(recall, &end);
        ok = end != recall && *end == '\0';
    }
    for (size_t i = 0; ok && i < VDB_PLAN_BUCKETS; ++i) {
        ok = read_size(file, &loaded.ef_by_bucket[i]);
    }
    char trailing;
    ok = ok && fscanf(file, " %c", &trailing) == EOF && !ferror(file) &&
        policy_valid(&loaded);
    fclose(file);
    if (!ok) {
        fputs("Invalid planner policy.\n", stderr);
        return false;
    }
    *policy = loaded;
    return true;
}

bool vdb_plan_save(const char *path, const VdbPlanPolicy *policy)
{
    if (!policy_valid(policy)) {
        fputs("Invalid planner policy.\n", stderr);
        return false;
    }
    FILE *file = vdb_fopen(path, "wx");
    if (file == NULL) {
        perror("Create planner policy");
        return false;
    }
    bool ok = fprintf(file, "VDBPLAN1\n%zu %zu %zu %.17g\n", policy->count,
                      policy->dimensions, policy->k, policy->target_recall) > 0;
    for (size_t i = 0; ok && i < VDB_PLAN_BUCKETS; ++i) {
        ok = fprintf(file, "%zu%c", policy->ef_by_bucket[i],
                     i + 1 == VDB_PLAN_BUCKETS ? '\n' : ' ') > 0;
    }
    if (fclose(file) == EOF) {
        ok = false;
    }
    if (!ok) {
        fputs("Unable to write planner policy.\n", stderr);
    }
    return ok;
}
