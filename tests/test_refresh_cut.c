/* In the POSIX sync test, interrupt the SDK just after it has closed the
 * captured log and before it copies the pinned graph. No timing assumptions
 * or test hooks in the production library are required. */
#include "vdb.h"
#include "vector_db.h"

#include <sys/wait.h>
#include <unistd.h>

static const char *database;
static unsigned racing_id;
static enum { NORMAL, RACE, REFUSE, EXIT_AFTER_ACK } action;

static bool append_point(unsigned id)
{
    float v[96] = {0};
    v[0] = (float)id;
    return vdb_sdk_add(database, id, 1, v, 96) == VDB_OK;
}

static VdbGraph *interrupt_copy(const VdbStore *store, const VdbGraph *old)
{
    if ((uintptr_t)vdb_store_data(store)->vectors % 64) return NULL;
    if (action != NORMAL) {
        /* This append would deadlock if the builder retained the guard. */
        if (!append_point(racing_id)) return NULL;
        if (action == EXIT_AFTER_ACK) _exit(73);
        if (action == REFUSE) return NULL;
    }
    return vdb_graph_extend_copy(store, old);
}

#define vdb_graph_extend_copy interrupt_copy
#include "../src/sdk.c"
#undef vdb_graph_extend_copy

static bool view(VdbReader *reader, unsigned rows)
{
    VdbInfo info;
    VdbResult hit;
    size_t count;
    float q[96] = {0};
    q[0] = (float)rows;
    return vdb_sdk_info(reader, &info) == VDB_OK && info.records == rows &&
           vdb_sdk_search(reader, q, 96, 1, NULL, &hit, &count) == VDB_OK &&
           count == 1 && hit.id == rows && hit.squared_distance == 0;
}

bool test_refresh_cut(const char *path)
{
    database = path;
    VdbReader *reader = NULL, *peer = NULL;
    if (vdb_sdk_create(path, 96) != VDB_OK || !append_point(1) ||
        vdb_sdk_open(path, 64, VDB_REORDER_GRAPH, &reader) != VDB_OK ||
        vdb_sdk_open(path, 64, VDB_REORDER_GRAPH, &peer) != VDB_OK) goto failed;

    action = RACE;
    racing_id = 3;
    if (!append_point(2) || vdb_sdk_refresh(reader) != VDB_OK ||
        !view(reader, 2) || !view(peer, 1)) goto failed;
    uintptr_t rows = (uintptr_t)vdb_store_data(reader->snapshot->store)->vectors;
    action = NORMAL;
    if (vdb_sdk_refresh(reader) != VDB_OK || !view(reader, 3) ||
        rows != (uintptr_t)vdb_store_data(reader->snapshot->store)->vectors) goto failed;

    action = REFUSE;
    racing_id = 5;
    if (!append_point(4) || vdb_sdk_refresh(reader) != VDB_INDEX_FAILED ||
        !view(reader, 3) || !view(peer, 1)) goto failed;
    action = NORMAL;
    if (vdb_sdk_refresh(reader) != VDB_OK || !view(reader, 5)) goto failed;

    if (!append_point(6)) goto failed;
    pid_t child = fork();
    if (child == 0) {
        action = EXIT_AFTER_ACK;
        racing_id = 7;
        (void)vdb_sdk_refresh(reader);
        _exit(1);
    }
    int status;
    if (child < 0 || waitpid(child, &status, 0) != child || !WIFEXITED(status) ||
        WEXITSTATUS(status) != 73 || !view(reader, 5) || !view(peer, 1)) goto failed;
    vdb_sdk_close(peer);
    vdb_sdk_close(reader);
    bool ok = vdb_sdk_open(path, 64, VDB_REORDER_GRAPH, &reader) == VDB_OK && view(reader, 7);
    vdb_sdk_close(reader);
    return ok;

failed:
    vdb_sdk_close(peer);
    vdb_sdk_close(reader);
    return false;
}
