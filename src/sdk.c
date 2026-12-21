#include "vector_db.h"
#include "sdk_internal.h"
#include "vdb.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
static SRWLOCK file_mutex = SRWLOCK_INIT;
void vdb_sdk_lock_files(void) { AcquireSRWLockExclusive(&file_mutex); }
void vdb_sdk_unlock_files(void) { ReleaseSRWLockExclusive(&file_mutex); }
/* Windows range locks already serialize distinct handles in one process. */
typedef SRWLOCK WriterLock;
static bool writer_init(WriterLock *l) { InitializeSRWLock(l); return true; }
static void writer_destroy(WriterLock *l) { (void)l; }
static void writer_lock(WriterLock *l) { AcquireSRWLockExclusive(l); }
static void writer_unlock(WriterLock *l) { ReleaseSRWLockExclusive(l); }
typedef struct { int unused; } DatabaseGuard;
static void acquire_database(DatabaseGuard *g, const char *path) { (void)g; (void)path; }
static void release_database(DatabaseGuard *g) { (void)g; }
#else
#include <pthread.h>
#include <sys/stat.h>
typedef pthread_mutex_t WriterLock;
static bool writer_init(WriterLock *l) { return pthread_mutex_init(l, NULL) == 0; }
static void writer_destroy(WriterLock *l) { pthread_mutex_destroy(l); }
static void writer_lock(WriterLock *l) { pthread_mutex_lock(l); }
static void writer_unlock(WriterLock *l) { pthread_mutex_unlock(l); }

/* POSIX record locks are process-wide. Key by device and inode so aliases
 * share the guard. Never open/close a second descriptor to identify a file:
 * that would release the current owner's record lock. */
typedef struct DatabaseGuard {
    struct stat identity;
    struct DatabaseGuard *next;
    bool exclusive;
} DatabaseGuard;
static pthread_rwlock_t file_gate = PTHREAD_RWLOCK_INITIALIZER;
static pthread_mutex_t registry = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t released = PTHREAD_COND_INITIALIZER;
static DatabaseGuard *active;

void vdb_sdk_lock_files(void) { pthread_rwlock_wrlock(&file_gate); }
void vdb_sdk_unlock_files(void) { pthread_rwlock_unlock(&file_gate); }

static void acquire_database(DatabaseGuard *g, const char *path)
{
    pthread_rwlock_rdlock(&file_gate);
    pthread_mutex_lock(&registry);
    for (;;) {
        if (stat(path, &g->identity) != 0) {
            pthread_mutex_unlock(&registry);
            pthread_rwlock_unlock(&file_gate);
            vdb_sdk_lock_files();
            g->exclusive = true;
            return;
        }
        DatabaseGuard *owner = active;
        while (owner && (owner->identity.st_dev != g->identity.st_dev ||
                         owner->identity.st_ino != g->identity.st_ino)) owner = owner->next;
        if (!owner) break;
        pthread_cond_wait(&released, &registry);
    }
    g->exclusive = false;
    g->next = active;
    active = g;
    pthread_mutex_unlock(&registry);
}

static void release_database(DatabaseGuard *g)
{
    if (!g->exclusive) {
        pthread_mutex_lock(&registry);
        DatabaseGuard **p = &active;
        while (*p != g) p = &(*p)->next;
        *p = g->next;
        pthread_cond_broadcast(&released);
        pthread_mutex_unlock(&registry);
    }
    pthread_rwlock_unlock(&file_gate);
}
#endif

typedef struct {
    VdbStore *store;
    VdbGraph *graph;
    VdbSearchWorkspace *workspace;
} Snapshot;

struct VdbReader {
    char *path;
    size_t ef;
    bool reorder;
    Snapshot snapshot;
    VdbHit *scratch;
    size_t scratch_capacity;
};

uint32_t vdb_sdk_abi_version(void)
{
    return VDB_SDK_ABI_VERSION;
}

const char *vdb_sdk_status_message(VdbStatus status)
{
    switch (status) {
    case VDB_OK: return "OK";
    case VDB_INVALID_ARGUMENT: return "Invalid path, dimensions, vector, or search options";
    case VDB_OPEN_FAILED: return "Could not open the database snapshot";
    case VDB_WRITE_FAILED: return "Could not create or append to the database";
    case VDB_INDEX_FAILED: return "Could not prepare the HNSW index";
    case VDB_ALLOCATION_FAILED: return "Could not allocate search or snapshot memory";
    case VDB_MODEL_FAILED: return "Could not load the collection's built-in Blink-8M model";
    case VDB_TEXT_FAILED: return "Text could not be embedded. Check UTF-8, token count, and empty input";
    case VDB_CORRUPT_COLLECTION: return "Invalid collection header or damaged document record";
    default: return "Unknown Vector DB status";
    }
}

static bool valid_vector(const float *vector, size_t dimensions)
{
    if (vector == NULL || dimensions == 0 || dimensions > VDB_MAX_DIMENSIONS) {
        return false;
    }
    /* Use the same IEEE binary32 exponent test as the log decoder. An
     * OR reduction lets compilers check a full register per iteration. */
    uint32_t invalid = 0;
    for (size_t i = 0; i < dimensions; ++i) {
        uint32_t bits;
        memcpy(&bits, vector + i, sizeof(bits));
        invalid |= (bits & UINT32_C(0x7f800000)) == UINT32_C(0x7f800000);
    }
    return invalid == 0;
}

VdbStatus vdb_sdk_create(const char *path, size_t dimensions)
{
    if (path == NULL || *path == '\0' || dimensions == 0 || dimensions > VDB_MAX_DIMENSIONS) {
        return VDB_INVALID_ARGUMENT;
    }
    vdb_sdk_lock_files();
    bool created = vdb_store_init(path, dimensions);
    vdb_sdk_unlock_files();
    return created ? VDB_OK : VDB_WRITE_FAILED;
}

struct VdbWriter {
    char *path;
    VdbStore *cached;
    WriterLock lock;
};

VdbStatus vdb_sdk_writer_open(const char *path, VdbWriter **out)
{
    if (!out) return VDB_INVALID_ARGUMENT;
    *out = NULL;
    if (!path || !*path) return VDB_INVALID_ARGUMENT;
    VdbWriter *writer = calloc(1, sizeof(*writer));
    if (!writer) return VDB_ALLOCATION_FAILED;
    writer->path = malloc(strlen(path) + 1);
    if (!writer->path) {
        free(writer);
        return VDB_ALLOCATION_FAILED;
    }
    memcpy(writer->path, path, strlen(path) + 1);
    if (!writer_init(&writer->lock)) {
        free(writer->path);
        free(writer);
        return VDB_ALLOCATION_FAILED;
    }
    *out = writer;
    return VDB_OK;
}

void vdb_sdk_writer_close(VdbWriter *writer)
{
    if (!writer) return;
    vdb_store_close(writer->cached);
    writer_destroy(&writer->lock);
    free(writer->path);
    free(writer);
}

static VdbStatus append(VdbWriter *writer, const char *path, const uint64_t *ids,
                        const uint32_t *tags, const float *vectors, size_t count, size_t dimensions)
{
    if (!path || !*path || !ids || !vectors || !count || !dimensions ||
        dimensions > VDB_MAX_DIMENSIONS || count > SIZE_MAX / dimensions / sizeof(float) ||
        count > SIZE_MAX / sizeof(*ids)) return VDB_INVALID_ARGUMENT;
    for (size_t i = 0; i < count; ++i) {
        if (!valid_vector(vectors + i * dimensions, dimensions)) return VDB_INVALID_ARGUMENT;
    }
    if (writer) writer_lock(&writer->lock);
    DatabaseGuard guard;
    acquire_database(&guard, path);
    VdbStore *store = vdb_store_resume(writer ? writer->cached : NULL, path);
    if (writer) writer->cached = NULL;
    VdbStatus status = VDB_OPEN_FAILED;
    if (store != NULL) {
        status = VDB_INVALID_ARGUMENT;
        if (vdb_store_data(store)->dimensions == dimensions) {
            status = vdb_store_add_batch(store, ids, tags, vectors, count) ? VDB_OK : VDB_WRITE_FAILED;
        }
        if (writer) writer->cached = vdb_store_pause(store);
        else vdb_store_close(store);
    }
    release_database(&guard);
    if (writer) writer_unlock(&writer->lock);
    return status;
}

VdbStatus vdb_sdk_add(const char *path, uint64_t id, uint32_t tag,
                      const float *vector, size_t dimensions)
{
    return append(NULL, path, &id, &tag, vector, 1, dimensions);
}

VdbStatus vdb_sdk_writer_add(VdbWriter *writer, uint64_t id, uint32_t tag,
                             const float *vector, size_t dimensions)
{
    if (!writer) return VDB_INVALID_ARGUMENT;
    return append(writer, writer->path, &id, &tag, vector, 1, dimensions);
}

VdbStatus vdb_sdk_writer_add_batch(VdbWriter *writer, const uint64_t *ids,
                                   const uint32_t *tags, const float *vectors,
                                   size_t count, size_t dimensions)
{
    if (!writer) return VDB_INVALID_ARGUMENT;
    return append(writer, writer->path, ids, tags, vectors, count, dimensions);
}

static void close_snapshot(Snapshot snapshot)
{
    vdb_search_workspace_free(snapshot.workspace);
    vdb_graph_free(snapshot.graph);
    vdb_store_close(snapshot.store);
}

static VdbStatus load_snapshot(const VdbReader *reader, Snapshot *snapshot)
{
    if (!snapshot->store && reader->reorder) {
        snapshot->graph = vdb_graph_load_layout(reader->path, &snapshot->store);
    }
    if (snapshot->store == NULL) {
        VdbStore *old = reader->snapshot.store;
        snapshot->store = vdb_store_snapshot_split(reader->path, true, reader->reorder ? old : NULL);
        if (snapshot->store == NULL) {
            return VDB_OPEN_FAILED;
        }
    }
    size_t rows = vdb_store_data(snapshot->store)->count;
    if (reader->ef == 0 || rows == 0) {
        return VDB_OK;
    }
    if (snapshot->graph == NULL) {
        snapshot->graph = vdb_graph_cached(snapshot->store, reader->path, false);
        if (snapshot->graph == NULL) {
            return VDB_INDEX_FAILED;
        }
        if (reader->reorder) {
            if (!vdb_graph_reorder(snapshot->graph)) {
                return VDB_INDEX_FAILED;
            }
            (void)vdb_graph_save_layout(reader->path, snapshot->store, snapshot->graph);
        }
    }
    snapshot->workspace = vdb_search_workspace_create(rows);
    return snapshot->workspace == NULL ? VDB_ALLOCATION_FAILED : VDB_OK;
}

VdbStatus vdb_sdk_open(const char *path, size_t ef, int32_t reorder, VdbReader **out)
{
    if (out == NULL) {
        return VDB_INVALID_ARGUMENT;
    }
    *out = NULL;
    if (path == NULL || *path == '\0' || (reorder != 0 && (reorder != 1 || ef == 0))) {
        return VDB_INVALID_ARGUMENT;
    }
    VdbReader *reader = calloc(1, sizeof(*reader));
    if (reader == NULL) {
        return VDB_ALLOCATION_FAILED;
    }
    size_t length = strlen(path) + 1;
    reader->path = malloc(length);
    if (reader->path == NULL) {
        free(reader);
        return VDB_ALLOCATION_FAILED;
    }
    memcpy(reader->path, path, length);
    reader->ef = ef;
    reader->reorder = reorder != 0;
    VdbStatus status = vdb_sdk_refresh(reader);
    if (status == VDB_OK) {
        *out = reader;
    } else {
        vdb_sdk_close(reader);
    }
    return status;
}

VdbStatus vdb_sdk_refresh(VdbReader *reader)
{
    if (reader == NULL) {
        return VDB_INVALID_ARGUMENT;
    }
    Snapshot replacement = {0};
    DatabaseGuard guard;
    acquire_database(&guard, reader->path);
    VdbStore *old = reader->snapshot.store;
    size_t rows = old ? vdb_store_data(old)->count : 0;
    uint64_t fingerprint = old ? vdb_store_fingerprint(old) : 0;
    if (old && vdb_store_refresh_prefix(old, reader->path, reader->reorder)) {
        if (vdb_store_data(old)->count == rows) {
            release_database(&guard);
            return VDB_OK;
        }
        replacement.store = old;
    }
    VdbStatus status = load_snapshot(reader, &replacement);
    if (old && replacement.store == old) {
        if (status == VDB_OK) reader->snapshot.store = NULL;
        else {
            vdb_store_restore(old, rows, fingerprint);
            replacement.store = NULL;
        }
    }
    release_database(&guard);
    if (status == VDB_OK) {
        close_snapshot(reader->snapshot);
        reader->snapshot = replacement;
    } else {
        close_snapshot(replacement);
    }
    return status;
}

void vdb_sdk_close(VdbReader *reader)
{
    if (reader != NULL) {
        close_snapshot(reader->snapshot);
        free(reader->scratch);
        free(reader->path);
        free(reader);
    }
}

VdbStatus vdb_sdk_info(const VdbReader *reader, VdbInfo *info)
{
    if (reader == NULL || info == NULL) {
        return VDB_INVALID_ARGUMENT;
    }
    const VdbData *data = vdb_store_data(reader->snapshot.store);
    *info = (VdbInfo){.dimensions = data->dimensions, .records = data->count};
    return VDB_OK;
}

VdbStatus vdb_sdk_search(VdbReader *reader, const float *query, size_t dimensions,
                         size_t k, const uint32_t *tag, VdbResult *results, size_t *written)
{
    if (written == NULL) {
        return VDB_INVALID_ARGUMENT;
    }
    *written = 0;
    if (reader == NULL || k == 0 || results == NULL || !valid_vector(query, dimensions)) {
        return VDB_INVALID_ARGUMENT;
    }
    const VdbData *data = vdb_store_data(reader->snapshot.store);
    if (dimensions != data->dimensions) {
        return VDB_INVALID_ARGUMENT;
    }
    k = k < data->count ? k : data->count;
    if (k == 0) {
        return VDB_OK;
    }
    if (k > reader->scratch_capacity) {
        if (k > SIZE_MAX / sizeof(VdbHit)) {
            return VDB_ALLOCATION_FAILED;
        }
        VdbHit *scratch = realloc(reader->scratch, k * sizeof(*scratch));
        if (scratch == NULL) {
            return VDB_ALLOCATION_FAILED;
        }
        reader->scratch = scratch;
        reader->scratch_capacity = k;
    }
    size_t count = reader->snapshot.graph == NULL
        ? vdb_exact(data, query, k, tag, reader->scratch)
        : vdb_graph_search_with_workspace(reader->snapshot.graph, reader->snapshot.workspace,
                                          query, k, reader->ef, tag, reader->scratch);
    if (count == SIZE_MAX) {
        return VDB_ALLOCATION_FAILED;
    }
    for (size_t i = 0; i < count; ++i) {
        results[i] = (VdbResult){.id = reader->scratch[i].id,
                                 .squared_distance = reader->scratch[i].distance};
    }
    *written = count;
    return VDB_OK;
}
