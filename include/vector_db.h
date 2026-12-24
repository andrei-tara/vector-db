#ifndef VECTOR_DB_SDK_H
#define VECTOR_DB_SDK_H

#include <stddef.h>
#include <stdint.h>

#if defined(_WIN32) && defined(VDB_SDK_BUILD)
#define VDB_SDK_API __declspec(dllexport)
#elif defined(_WIN32)
#define VDB_SDK_API __declspec(dllimport)
#else
#define VDB_SDK_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define VDB_SDK_ABI_VERSION 1

typedef struct VdbReader VdbReader;
typedef struct VdbCollection VdbCollection;
typedef int32_t VdbStatus;

enum {
    VDB_OK = 0,
    VDB_INVALID_ARGUMENT = 1,
    VDB_OPEN_FAILED = 2,
    VDB_WRITE_FAILED = 3,
    VDB_INDEX_FAILED = 4,
    VDB_ALLOCATION_FAILED = 5,
    VDB_MODEL_FAILED = 6,
    VDB_TEXT_FAILED = 7,
    VDB_CORRUPT_COLLECTION = 8,
    VDB_ALREADY_EXISTS = 9, /* Exclusive create lost a race. No other error is retryable as open. */
};

typedef struct {
    size_t dimensions;
    size_t records;
} VdbInfo;

typedef struct {
    uint64_t id;
    double squared_distance;
} VdbResult;

VDB_SDK_API uint32_t vdb_sdk_abi_version(void);
VDB_SDK_API const char *vdb_sdk_status_message(VdbStatus status);

/* Paths are UTF-8. Create is exclusive and add rejects duplicate IDs. */
VDB_SDK_API VdbStatus vdb_sdk_create(const char *path, size_t dimensions);
VDB_SDK_API VdbStatus vdb_sdk_add(const char *path, uint64_t id, uint32_t tag,
                                  const float *vector, size_t dimensions);

/* Reuse the validated ID table across durable appends. Open copies the path,
 * file validation is lazy. Close only after all writer calls have finished. */
typedef struct VdbWriter VdbWriter;
VDB_SDK_API VdbStatus vdb_sdk_writer_open(const char *path, VdbWriter **out);
VDB_SDK_API VdbStatus vdb_sdk_writer_add(VdbWriter *writer, uint64_t id, uint32_t tag,
                                         const float *vector, size_t dimensions);
/* Group commit for count > 0. Supply count IDs, optional count tags and
 * count * dimensions row-major floats. Keep inputs unchanged during the call.
 * Validation errors write nothing. I/O failure may leave a complete prefix.
 * A successful return means every record has been synced. */
VDB_SDK_API VdbStatus vdb_sdk_writer_add_batch(VdbWriter *writer, const uint64_t *ids,
                                               const uint32_t *tags, const float *vectors,
                                               size_t count, size_t dimensions);
VDB_SDK_API void vdb_sdk_writer_close(VdbWriter *writer);

/* A reader holds a snapshot until refresh succeeds. ef=0 selects exact
 * search. A positive ef selects HNSW and enables optional reordering.
 * Serialize calls on a reader, including close. Separate readers may
 * search concurrently. */
/* HNSW flags may be combined. Fallback scans the pinned snapshot only
 * when a tagged approximate search retained fewer than k matches. */
enum { VDB_REORDER_GRAPH = 1, VDB_FILTER_FALLBACK = 2 };
VDB_SDK_API VdbStatus vdb_sdk_open(const char *path, size_t ef, int32_t flags,
                                   VdbReader **out);
VDB_SDK_API VdbStatus vdb_sdk_refresh(VdbReader *reader);
VDB_SDK_API void vdb_sdk_close(VdbReader *reader);
VDB_SDK_API VdbStatus vdb_sdk_info(const VdbReader *reader, VdbInfo *info);

/* Validate the committed log without materializing a search snapshot. */
VDB_SDK_API VdbStatus vdb_sdk_inspect(const char *path, VdbInfo *info);

/* Row-major queries, one shared optional filter, k result slots per query.
 * written[i] is the valid length at results + i*k on success. */
VDB_SDK_API VdbStatus vdb_sdk_search_batch(VdbReader *reader, const float *queries,
    size_t count, size_t dimensions, size_t k, const uint32_t *tag, VdbResult *results, size_t *written);

/* Results have capacity k. A NULL tag searches all rows. Keep the query
 * and tag valid and unchanged until the call returns. */
VDB_SDK_API VdbStatus vdb_sdk_search(VdbReader *reader, const float *query, size_t dimensions,
                                     size_t k, const uint32_t *tag, VdbResult *results, size_t *written);

typedef struct {
    uint64_t id;
    uint32_t tag;
    double squared_distance;
    size_t byte_start;
    size_t byte_end;
    const char *passage;
} VdbDocumentResult;

/* A positive chunk_tokens creates a new file exclusively. Zero opens an
 * existing collection using its saved chunk size. The model is built in.
 * Serialize operations on each handle, including close. Paths and text
 * are NUL-terminated UTF-8. */
VDB_SDK_API VdbStatus vdb_collection_open(const char *path, size_t chunk_tokens, VdbCollection **out);
VDB_SDK_API void vdb_collection_close(VdbCollection *collection);
VDB_SDK_API VdbStatus vdb_collection_upsert(VdbCollection *collection, uint64_t id, uint32_t tag,
                                          const char *text);
VDB_SDK_API VdbStatus vdb_collection_delete(VdbCollection *collection, uint64_t id);

typedef struct {
    uint64_t before_bytes;
    uint64_t after_bytes;
} VdbCompactionStats;

/* Replace history with live records while retaining their stored embeddings.
 * Use compaction-aware SDKs for concurrent access to the same pathname. */
VDB_SDK_API VdbStatus vdb_collection_compact(VdbCollection *collection, VdbCompactionStats *stats);
/* Set the minimum obsolete bytes on this handle, initially 8 MiB. Zero disables automatic
 * compaction. A committed write can compact when at least half the log
 * record bytes are obsolete and the configured minimum has been reached. */
VDB_SDK_API VdbStatus vdb_collection_set_auto_compaction(VdbCollection *collection,
                                                        uint64_t min_obsolete_bytes);

/* Results are owned by the caller. Each hit is the closest passage from one
 * document. A NULL tag searches all documents. Results survive handle close. */
VDB_SDK_API VdbStatus vdb_collection_search(VdbCollection *collection, const char *query, size_t k,
                                          const uint32_t *tag, VdbDocumentResult **out, size_t *count);
VDB_SDK_API void vdb_collection_results_free(VdbDocumentResult *results, size_t count);

#ifdef __cplusplus
}
#endif

#endif
