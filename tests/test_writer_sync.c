/* Redirect fsync only in this test target. Call the real function except
 * for one simulated device error after the complete frame was written. */
#undef fsync
#if defined(__APPLE__) && !defined(_DARWIN_C_SOURCE)
#define _DARWIN_C_SOURCE
#endif
#include "vdb.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

static unsigned calls;
static bool fail;

int test_fsync(int fd)
{
    ++calls;
    if (fail) {
        errno = EIO;
        return -1;
    }
    return fsync(fd);
}

static bool run(const char *path)
{
    if (!vdb_store_init(path, 2)) return false;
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
    vdb_store_close(store);
    store = vdb_store_snapshot(path, false);
    ok = ok && store && vdb_store_data(store)->count == 4;
    vdb_store_close(store);
    return ok;
}

int main(void)
{
    char dir[] = "writer-sync-XXXXXX";
    if (!mkdtemp(dir)) return 1;
    char path[sizeof(dir) + sizeof("/db")];
    snprintf(path, sizeof(path), "%s/db", dir);
    bool ok = run(path);
    unlink(path);
    rmdir(dir);
    return ok ? 0 : 1;
}
