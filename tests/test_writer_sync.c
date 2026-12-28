/* Redirect fsync in this test target only. Inject failed file and directory
 * syncs around creation and failed syncs after writing complete frames. */
#undef fsync
#if defined(__APPLE__) && !defined(_DARWIN_C_SOURCE)
#define _DARWIN_C_SOURCE
#endif
#include "vdb.h"
#include "vector_db.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/stat.h>

static unsigned calls;
static bool fail, fail_directory;
static unsigned directories;

int test_fsync(int fd)
{
    struct stat info;
    if (fstat(fd, &info)) abort();
    ++calls;
    if (S_ISDIR(info.st_mode)) ++directories;
    if (fail || (fail_directory && S_ISDIR(info.st_mode))) {
        errno = EIO;
        return -1;
    }
    return fsync(fd);
}

static bool run(const char *path)
{
    bool exists;
    fail = true;
    if (vdb_store_create(path, 2, &exists) || exists || access(path, F_OK) == 0) return false;
    fail = false;
    fail_directory = true;
    if (vdb_store_create(path, 2, &exists) || exists || access(path, F_OK)) return false;
    fail_directory = false;
    if (vdb_store_create(path, 2, &exists) || !exists || directories != 1) return false;
    if (unlink(path) || !vdb_store_init(path, 2) || directories != 2) return false;
    unsigned first = calls;
    const float vector[] = {1, 2};
    VdbStore *store = NULL;
    for (unsigned id = 0; id < 3; ++id) {
        store = vdb_store_resume(store, path);
        if (!store) return false;
        fail = id == 2;
        bool ok = vdb_store_add(store, id, 0, vector);
        store = vdb_store_pause(store);
        if (ok == fail || (store == NULL) != fail || calls != first + id + 1) {
            vdb_store_close(store);
            return false;
        }
    }
    /* The failed append cannot be acknowledged. Its frame is visible,
     * so a retry must validate the log and reject the duplicate. */
    fail = false;
    store = vdb_store_resume(NULL, path);
    if (!store) return false;
    bool ok = !vdb_store_add(store, 2, 0, vector) && calls == first + 3 &&
              vdb_store_add(store, 3, 0, vector) && calls == first + 4;
    const uint64_t ids[] = {4, 5, 6, 7};
    const float rows[] = {1, 2, 3, 4, 5, 6, 7, 8};
    ok = ok && vdb_store_add_batch(store, ids, NULL, rows, 2) && calls == first + 5;
    fail = true;
    ok = ok && !vdb_store_add_batch(store, ids + 2, NULL, rows + 4, 2) && calls == first + 6;
    store = vdb_store_pause(store);
    if (store) {
        vdb_store_close(store);
        return false;
    }
    store = vdb_store_snapshot(path, false);
    ok = ok && store && vdb_store_data(store)->count == 8;
    vdb_store_close(store);
    return ok && directories == 2;
}

#ifdef VDB_BUILTIN_BLINK_BYTES
static bool collection_sync(const char *path)
{
    VdbCollection *collection = NULL;
    calls = directories = 0;
    fail = false;
    fail_directory = true;
    if (vdb_collection_open(path, 128, &collection) != VDB_WRITE_FAILED ||
        collection || calls != 2 || directories != 1) return false;
    fail_directory = false;
    if (vdb_collection_open(path, 128, &collection) != VDB_ALREADY_EXISTS || collection) return false;
    if (vdb_collection_open(path, 0, &collection) != VDB_OK) return false;
    vdb_collection_close(collection);
    if (unlink(path)) return false;

    calls = directories = 0;
    if (vdb_collection_open(path, 128, &collection) != VDB_OK) return false;
    VdbCompactionStats stats;
    bool ok = calls == 2 && directories == 1 &&
        vdb_collection_upsert(collection, 1, 0, "A document") == VDB_OK && calls == 3 &&
        vdb_collection_upsert(collection, 1, 0, "Replacement") == VDB_OK && calls == 4 &&
        vdb_collection_compact(collection, &stats) == VDB_OK && calls == 6 && directories == 2;
    vdb_collection_close(collection);
    return ok;
}
#endif

bool test_refresh_cut(const char *path);

int main(void)
{
    char dir[] = "writer-sync-XXXXXX";
    if (!mkdtemp(dir)) return 1;
    char path[sizeof(dir) + sizeof("/db")];
    snprintf(path, sizeof(path), "%s/db", dir);
    bool ok = run(path);
    unlink(path);
    fail = false;
    ok = ok && test_refresh_cut(path);
    unlink(path);
    char cache[sizeof(path) + sizeof(".hnsw.layout")];
    snprintf(cache, sizeof(cache), "%s.hnsw", path);
    unlink(cache);
    snprintf(cache, sizeof(cache), "%s.hnsw.layout", path);
    unlink(cache);
#ifdef VDB_BUILTIN_BLINK_BYTES
    ok = ok && collection_sync(path);
    unlink(path);
    char lock[sizeof(path) + sizeof(".lock")];
    snprintf(lock, sizeof(lock), "%s.lock", path);
    unlink(lock);
#endif
    rmdir(dir);
    return ok ? 0 : 1;
}
