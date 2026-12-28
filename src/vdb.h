#ifndef VDB_H
#define VDB_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define VDB_MAX_DIMENSIONS 4096U
#define VDB_PLAN_BUCKETS 8

typedef struct {
    size_t dimensions;
    size_t count;
    uint64_t *ids;
    uint32_t *tags;
    float *vectors;
} VdbData;

typedef struct {
    uint64_t id;
    double distance;
} VdbHit;

typedef struct VdbGraph VdbGraph;
typedef struct VdbSearchWorkspace VdbSearchWorkspace;
typedef struct VdbStore VdbStore;

typedef struct {
    size_t k;
    size_t count;
    size_t dimensions;
    double target_recall;
    size_t ef_by_bucket[VDB_PLAN_BUCKETS];
} VdbPlanPolicy;

double vdb_distance(const float *left, const float *right, size_t dimensions);
size_t vdb_exact(const VdbData *data, const float *query, size_t k,
                 const uint32_t *tag, VdbHit *out);
enum { VDB_BATCH_QUERIES = 8, VDB_BATCH_K = 64 };
/* Caller validates 1..VDB_BATCH_QUERIES rows and 1..VDB_BATCH_K results per row. */
void vdb_exact_batch(const VdbData *data, const float *queries, size_t count, size_t k,
                     const uint32_t *tag, VdbHit *hits, size_t *written);
size_t vdb_exact_rows(const VdbData *data, const float *query, size_t k,
                      const size_t *rows, size_t eligible, VdbHit *out);

/* The graph borrows immutable data for its lifetime. Searches return SIZE_MAX
 * on allocation failure. An optional tag filters the discovered candidates. */
VdbGraph *vdb_graph_build(const VdbData *data);
VdbGraph *vdb_graph_extend_copy(const VdbStore *snapshot, const VdbGraph *old);
VdbGraph *vdb_graph_cached(const VdbStore *snapshot, const char *path, bool explain);
/* Reorder a private graph and its exclusively owned, mutable rows with
 * unique IDs. Call after cache loading and before collecting row positions or
 * exposing the snapshot to readers. Requires compact row positions and at
 * most VDB_MAX_DIMENSIONS dimensions. Failure leaves the input intact. */
bool vdb_graph_reorder(VdbGraph *graph);
/* Load both reordered rows and graph from the same validated snapshot. A
 * cache miss leaves snapshot untouched. Free the graph before the snapshot. */
VdbGraph *vdb_graph_load_layout(const char *path, VdbStore **snapshot);
bool vdb_graph_save_layout(const char *path, VdbStore *snapshot, VdbGraph *graph);
void vdb_graph_free(VdbGraph *graph);
size_t vdb_graph_search(const VdbGraph *graph, const float *query, size_t k,
                        size_t ef, const uint32_t *tag, VdbHit *out);
/* A workspace supports graphs with up to the given row capacity.
 * Give concurrent searches separate workspaces. NULL selects one-shot search. */
VdbSearchWorkspace *vdb_search_workspace_create(size_t capacity);
void vdb_search_workspace_free(VdbSearchWorkspace *workspace);
size_t vdb_graph_search_with_workspace(const VdbGraph *graph, VdbSearchWorkspace *workspace,
                                       const float *query, size_t k, size_t ef,
                                       const uint32_t *tag, VdbHit *out);

extern const unsigned vdb_plan_percentages[VDB_PLAN_BUCKETS];
size_t vdb_plan_min_eligible(size_t bucket, size_t count);
size_t vdb_plan_bucket(size_t eligible, size_t count);
size_t vdb_plan_ef(const VdbPlanPolicy *policy, const VdbData *data,
                   size_t k, size_t eligible);
bool vdb_plan_load(const char *path, VdbPlanPolicy *policy);
bool vdb_plan_save(const char *path, const VdbPlanPolicy *policy);

/* Tag and rows describe the same filter. NULL tag means the full corpus.
 * Returns SIZE_MAX on a search error and flags an exact fallback for short
 * HNSW results when the filter has more eligible rows. */
size_t vdb_plan_search(const VdbData *data, const VdbGraph *graph,
                       const float *query, size_t k, const uint32_t *tag,
                       const size_t *rows, size_t eligible, size_t ef,
                       VdbHit *out, bool *fallback);
size_t vdb_plan_search_with_workspace(const VdbData *data, const VdbGraph *graph,
                                     VdbSearchWorkspace *workspace, const float *query, size_t k,
                                     const uint32_t *tag, const size_t *rows, size_t eligible,
                                     size_t ef, VdbHit *out, bool *fallback);

/* Error details are written to stderr. A store owns its file lock and data. */
bool vdb_store_init(const char *path, size_t dimensions);
bool vdb_store_create(const char *path, size_t dimensions, bool *exists);
VdbStore *vdb_store_open(const char *path, bool writable);
/* Load a read-only snapshot and release the file lock before returning. */
VdbStore *vdb_store_snapshot(const char *path, bool fingerprint);
/* When inherited is set, only the verified tail has been decoded. Complete
 * the private snapshot with vdb_graph_extend_copy before any query or save. */
typedef struct {
    const VdbStore *previous;
    size_t limit;
    bool inherited;
} VdbGrowth;
VdbStore *vdb_store_snapshot_split(const char *path, bool fingerprint, VdbGrowth *growth);
const VdbData *vdb_store_data(const VdbStore *store);
bool vdb_store_layout_is_mapped(const VdbStore *store);
uint64_t vdb_store_fingerprint(const VdbStore *store);
/* Resume a writer's ID index only after acquiring the current file lock. */
VdbStore *vdb_store_resume(VdbStore *cached, const char *path);
VdbStore *vdb_store_pause(VdbStore *store);
bool vdb_store_matches_prefix(const VdbStore *snapshot, const char *path, size_t rows, uint64_t fingerprint);
bool vdb_store_matches_legacy(const VdbStore *snapshot, const char *path, uint64_t fingerprint);
/* Publish a cache only while a fingerprinted snapshot still matches the log. */
bool vdb_store_publish_cache(const VdbStore *snapshot, const char *path,
                             const char *temporary, const char *cache_path);
bool vdb_store_add_batch(VdbStore *store, const uint64_t *ids, const uint32_t *tags,
                         const float *vectors, size_t count);
bool vdb_store_add(VdbStore *store, uint64_t id, uint32_t tag, const float *vector);
void vdb_store_close(VdbStore *store);

int vdb_benchmark(size_t count, size_t query_count, size_t dimensions);
int vdb_benchmark_embeddings(const char *embeddings, const char *policy_out);
int vdb_benchmark_embeddings_guarded(const char *embeddings, const char *policy_out,
                                     const char *baseline_policy);

#endif
