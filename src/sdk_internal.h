#ifndef VDB_SDK_INTERNAL_H
#define VDB_SDK_INTERNAL_H

/* POSIX locks are process-owned. Reserve the log inode and, for document
 * operations, its stable sidecar across compaction. No additional open/close
 * is permitted just to look up the identity. */
#ifdef _WIN32
typedef struct { int unused; } DatabaseGuard;
typedef DatabaseGuard CollectionGuard;
#else
#include <stdbool.h>
#include <sys/stat.h>
typedef struct DatabaseGuard {
    struct stat identity;
    struct DatabaseGuard *next;
    const char *sidecar;
    bool exclusive;
} DatabaseGuard;
typedef struct {
    DatabaseGuard db;
    struct stat lock;
    bool has_lock;
} CollectionGuard;
#endif

void vdb_collection_acquire(CollectionGuard *guard, const char *path, const char *sidecar);
void vdb_collection_release(CollectionGuard *guard);

#endif
