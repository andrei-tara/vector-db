#include "vector_db.h"
#include "sdk_internal.h"
#include "store_file.h"
#include "vdb.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
static SRWLOCK file_mutex = SRWLOCK_INIT;
void vdb_collection_acquire(CollectionGuard *guard, const char *path, const char *sidecar)
{
    (void)guard; (void)path; (void)sidecar;
    AcquireSRWLockExclusive(&file_mutex);
}
void vdb_collection_release(CollectionGuard *guard)
{
    (void)guard;
    ReleaseSRWLockExclusive(&file_mutex);
}
/* Windows range locks already serialize distinct handles in one process. */
typedef SRWLOCK WriterLock;
static bool writer_init(WriterLock *l) { InitializeSRWLock(l); return true; }
static void writer_destroy(WriterLock *l) { (void)l; }
static void writer_lock(WriterLock *l) { AcquireSRWLockExclusive(l); }
static void writer_unlock(WriterLock *l) { ReleaseSRWLockExclusive(l); }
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

static pthread_rwlock_t file_gate = PTHREAD_RWLOCK_INITIALIZER;
static pthread_mutex_t registry = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t released = PTHREAD_COND_INITIALIZER;
static DatabaseGuard *active;

static bool same_file(const struct stat *a, const struct stat *b)
{
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino;
}

static bool overlaps(const DatabaseGuard *a, const DatabaseGuard *b)
{
    if (same_file(&a->identity, &b->identity)) return true;
    if (!a->sidecar && !b->sidecar) return false;
    const CollectionGuard *x = a->sidecar ? (const CollectionGuard *)a : NULL;
    const CollectionGuard *y = b->sidecar ? (const CollectionGuard *)b : NULL;
    if (x && y && strcmp(a->sidecar, b->sidecar) == 0) return true;
    if (x && x->has_lock && same_file(&x->lock, &b->identity)) return true;
    if (y && y->has_lock && same_file(&y->lock, &a->identity)) return true;
    return x && y && x->has_lock && y->has_lock && same_file(&x->lock, &y->lock);
}

static void reserve_files(DatabaseGuard *g, const char *path, const char *sidecar)
{
    pthread_rwlock_rdlock(&file_gate);
    pthread_mutex_lock(&registry);
    g->sidecar = sidecar;
    for (;;) {
        /* Recheck both names after every wait. Compaction may have
         * replaced the inode or a writer may have created the sidecar. */
        if (stat(path, &g->identity) != 0) {
            pthread_mutex_unlock(&registry);
            pthread_rwlock_unlock(&file_gate);
            pthread_rwlock_wrlock(&file_gate);
            g->exclusive = true;
            return;
        }
        if (sidecar) {
            CollectionGuard *c = (CollectionGuard *)g;
            c->has_lock = stat(sidecar, &c->lock) == 0;
        }
        DatabaseGuard *owner = active;
        while (owner && !overlaps(g, owner)) owner = owner->next;
        if (!owner) break;
        pthread_cond_wait(&released, &registry);
    }
    g->exclusive = false;
    g->next = active;
    active = g;
    pthread_mutex_unlock(&registry);
}

static void acquire_database(DatabaseGuard *g, const char *path)
{
    reserve_files(g, path, NULL);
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

void vdb_collection_acquire(CollectionGuard *g, const char *path, const char *sidecar)
{
    reserve_files(&g->db, path, sidecar);
}

void vdb_collection_release(CollectionGuard *g)
{
    release_database(&g->db);
}
#endif

/* Readers own their workspace and scratch, but can pin the same immutable
 * generation. Only live readers retain entries. Never hold this lock over
 * file I/O, graph construction or a query. */
#ifdef _WIN32
#define LOCK_INIT SRWLOCK_INIT
#else
#define LOCK_INIT PTHREAD_MUTEX_INITIALIZER
#endif
static WriterLock pool_lock = LOCK_INIT;
/* Only indexed cache misses take these locks. Serialize builders of the
 * same snapshot even while the database guard is dropped. Never wait for
 * one while holding a database guard. Writers never take a builder lock. */
static WriterLock builders[] = {
    LOCK_INIT, LOCK_INIT, LOCK_INIT, LOCK_INIT, LOCK_INIT, LOCK_INIT, LOCK_INIT, LOCK_INIT
};

static WriterLock *builder_lock(const char *path)
{
    size_t slot = 0;
    for (const unsigned char *p = (const unsigned char *)path; *p; ++p)
        slot = slot * 31 + *p;
    return &builders[slot % (sizeof(builders) / sizeof(builders[0]))];
}

typedef struct Snapshot {
    VdbStore *store;
    VdbGraph *graph;
    struct Snapshot *next;
    size_t refs, unsaved_rows;
    bool indexed, reorder;
    char *path;
} Snapshot;
static Snapshot *pool;

struct VdbReader {
    char *path;
    size_t ef;
    bool reorder, filter_fallback;
    Snapshot *snapshot;
    VdbSearchWorkspace *workspace;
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
    case VDB_ALREADY_EXISTS: return "Database already exists";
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
    bool exists;
    if (vdb_store_create(path, dimensions, &exists)) return VDB_OK;
    return exists ? VDB_ALREADY_EXISTS : VDB_WRITE_FAILED;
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

VdbStatus vdb_sdk_inspect(const char *path, VdbInfo *info)
{
    if (!path || !*path || !info) return VDB_INVALID_ARGUMENT;
    static VdbMetadata recent[16];
    size_t slot = 0;
    for (const unsigned char *p = (const unsigned char *)path; *p; ++p)
        slot = (slot * 31 + *p) % 16;
    DatabaseGuard guard;
    acquire_database(&guard, path);
    writer_lock(&pool_lock);
    VdbMetadata metadata = recent[slot];
    writer_unlock(&pool_lock);
    bool ok = vdb_store_inspect(path, &metadata);
    if (ok) {
        writer_lock(&pool_lock);
        recent[slot] = metadata;
        writer_unlock(&pool_lock);
        *info = (VdbInfo){metadata.dimensions, metadata.records};
    }
    release_database(&guard);
    return ok ? VDB_OK : VDB_OPEN_FAILED;
}

static void destroy_snapshot(Snapshot *s)
{
    vdb_graph_free(s->graph);
    vdb_store_close(s->store);
    free(s);
}

static void release_snapshot(Snapshot *s)
{
    if (!s) return;
    writer_lock(&pool_lock);
    bool last = --s->refs == 0;
    if (last) {
        Snapshot **link = &pool;
        while (*link != s) link = &(*link)->next;
        *link = s->next;
    }
    writer_unlock(&pool_lock);
    if (last) destroy_snapshot(s);
}

static Snapshot *find_snapshot(const VdbReader *reader)
{
    writer_lock(&pool_lock);
    Snapshot *s = pool;
    while (s && (s->indexed != (reader->ef != 0) || s->reorder != reader->reorder ||
                 strcmp(s->path, reader->path))) s = s->next;
    if (s) ++s->refs;
    writer_unlock(&pool_lock);
    if (s && !vdb_store_current(s->store, reader->path)) {
        release_snapshot(s);
        return NULL;
    }
    return s;
}

static VdbStatus load_snapshot(const VdbReader *reader, Snapshot *snapshot, DatabaseGuard *guard)
{
    if (reader->reorder) {
        snapshot->graph = vdb_graph_load_layout(reader->path, &snapshot->store);
        if (snapshot->graph) return VDB_OK;
    }
    const Snapshot *old = reader->snapshot;
    VdbGrowth growth = {.previous = old ? old->store : NULL};
    if (old && old->graph) {
        /* Bound both sidecar lag and the unreordered tail. The budget is
         * based on the last persistent generation, not each new count. */
        size_t base = vdb_store_data(old->store)->count - old->unsaved_rows;
        size_t budget = base / 256;
        if (budget < 2048) budget = 2048;
        if (budget > 16384) budget = 16384;
        growth.limit = budget - old->unsaved_rows;
    }
    snapshot->store = vdb_store_snapshot_split(reader->path, true, old ? &growth : NULL);
    if (!snapshot->store) return VDB_OPEN_FAILED;
    size_t rows = vdb_store_data(snapshot->store)->count;
    if (!reader->ef || !rows) return VDB_OK;
    if (growth.inherited) {
        /* The locked read is complete and its descriptor closed. The old
         * reader pins all sources. Concurrent appends belong to a later
         * generation and will fail the pool's current-generation check. */
        release_database(guard);
        snapshot->graph = vdb_graph_extend_copy(snapshot->store, old->graph);
        snapshot->unsaved_rows = old->unsaved_rows + rows - vdb_store_data(old->store)->count;
        acquire_database(guard, reader->path);
        return snapshot->graph ? VDB_OK : VDB_INDEX_FAILED;
    }
    snapshot->graph = vdb_graph_cached(snapshot->store, reader->path, false);
    if (!snapshot->graph) return VDB_INDEX_FAILED;
    if (reader->reorder) {
        if (!vdb_graph_reorder(snapshot->graph)) return VDB_INDEX_FAILED;
        (void)vdb_graph_save_layout(reader->path, snapshot->store, snapshot->graph);
    }
    return VDB_OK;
}

VdbStatus vdb_sdk_open(const char *path, size_t ef, int32_t flags, VdbReader **out)
{
    if (out == NULL) {
        return VDB_INVALID_ARGUMENT;
    }
    *out = NULL;
    if (path == NULL || *path == '\0' || (flags & ~(VDB_REORDER_GRAPH | VDB_FILTER_FALLBACK)) ||
        (flags != 0 && ef == 0)) {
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
    reader->reorder = (flags & VDB_REORDER_GRAPH) != 0;
    reader->filter_fallback = (flags & VDB_FILTER_FALLBACK) != 0;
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
    DatabaseGuard guard;
    acquire_database(&guard, reader->path);
    Snapshot *next = find_snapshot(reader);
    if (next && next == reader->snapshot) {
        release_snapshot(next);
        release_database(&guard);
        return VDB_OK;
    }
    WriterLock *builder = NULL;
    if (!next && reader->ef) {
        release_database(&guard);
        builder = builder_lock(reader->path);
        writer_lock(builder);
        acquire_database(&guard, reader->path);
        next = find_snapshot(reader);
    }
    if (!next) {
        size_t length = strlen(reader->path) + 1;
        next = calloc(1, sizeof(*next) + length);
        VdbStatus status = next ? load_snapshot(reader, next, &guard) : VDB_ALLOCATION_FAILED;
        if (status != VDB_OK) {
            if (next) destroy_snapshot(next);
            release_database(&guard);
            if (builder) writer_unlock(builder);
            return status;
        }
        next->path = (char *)(next + 1);
        memcpy(next->path, reader->path, length);
        next->indexed = reader->ef != 0;
        next->reorder = reader->reorder;
        next->refs = 1;
        writer_lock(&pool_lock);
        next->next = pool;
        pool = next;
        writer_unlock(&pool_lock);
    }
    release_database(&guard);
    if (builder) writer_unlock(builder);
    VdbSearchWorkspace *workspace = NULL;
    if (next->graph) {
        workspace = vdb_search_workspace_create(vdb_store_data(next->store)->count);
        if (!workspace) {
            release_snapshot(next);
            return VDB_ALLOCATION_FAILED;
        }
    }
    release_snapshot(reader->snapshot);
    vdb_search_workspace_free(reader->workspace);
    reader->snapshot = next;
    reader->workspace = workspace;
    return VDB_OK;
}

void vdb_sdk_close(VdbReader *reader)
{
    if (reader != NULL) {
        release_snapshot(reader->snapshot);
        vdb_search_workspace_free(reader->workspace);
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
    const VdbData *data = vdb_store_data(reader->snapshot->store);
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
    const VdbData *data = vdb_store_data(reader->snapshot->store);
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
    size_t count = reader->snapshot->graph == NULL
        ? vdb_exact(data, query, k, tag, reader->scratch)
        : vdb_graph_search_with_workspace(reader->snapshot->graph, reader->workspace,
                                          query, k, reader->ef, tag, reader->scratch);
    if (tag && count < k && reader->filter_fallback) {
        count = vdb_exact(data, query, k, tag, reader->scratch);
    }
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

VdbStatus vdb_sdk_search_batch(VdbReader *reader, const float *queries, size_t count,
                               size_t dimensions, size_t k, const uint32_t *tag,
                               VdbResult *results, size_t *written)
{
    if (!reader || !queries || !results || !written || !count || !dimensions || !k ||
        count > SIZE_MAX / sizeof(float) / dimensions ||
        count > SIZE_MAX / sizeof(*results) / k) return VDB_INVALID_ARGUMENT;
    const VdbData *data = vdb_store_data(reader->snapshot->store);
    if (dimensions != data->dimensions) return VDB_INVALID_ARGUMENT;
    for (size_t i = 0; i < count; ++i) {
        if (!valid_vector(queries + i * dimensions, dimensions)) return VDB_INVALID_ARGUMENT;
    }
    if (!reader->snapshot->graph && count > 1 && k <= VDB_BATCH_K) {
        VdbHit hits[VDB_BATCH_QUERIES * VDB_BATCH_K];
        for (size_t i = 0; i < count;) {
            size_t n = count - i < VDB_BATCH_QUERIES ? count - i : VDB_BATCH_QUERIES;
            vdb_exact_batch(data, queries + i * dimensions, n, k, tag, hits, written + i);
            for (size_t row = 0; row < n; ++row) {
                for (size_t j = 0; j < written[i + row]; ++j) {
                    VdbHit hit = hits[row * k + j];
                    results[(i + row) * k + j] = (VdbResult){hit.id, hit.distance};
                }
            }
            i += n;
        }
        return VDB_OK;
    }
    for (size_t i = 0; i < count; ++i) {
        VdbStatus rc = vdb_sdk_search(reader, queries + i * dimensions, dimensions, k,
                                      tag, results + i * k, written + i);
        if (rc != VDB_OK) return rc;
    }
    return VDB_OK;
}
