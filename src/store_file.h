#ifndef VDB_STORE_FILE_H
#define VDB_STORE_FILE_H

#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "vdb.h"

/* Check the log length with the log read lock held. Validating the
 * fingerprint releases the lock, as does closing the store. */
VdbStore *vdb_store_prepare_layout(const char *path, size_t dimensions, size_t count,
                                   uint64_t fingerprint, VdbData **data);
bool vdb_store_allocate_layout(VdbStore *snapshot);
VdbData *vdb_store_adopt_layout_map(VdbStore *snapshot, void *address, size_t length, uint64_t *ids);
bool vdb_store_validate_layout(VdbStore *snapshot);

#ifdef _WIN32
typedef void *VdbFile;
#define VDB_FILE_INVALID ((VdbFile)(intptr_t)-1)
#else
typedef int VdbFile;
#define VDB_FILE_INVALID (-1)
#endif

/* Cache only while the file identity, length and change times still match. */
typedef struct {
    uint64_t device, file, size, modified, changed;
} VdbFileStamp;
typedef struct {
    VdbFileStamp stamp;
    size_t dimensions, records;
    uint64_t fingerprint;
} VdbMetadata;
bool vdb_store_inspect(const char *path, VdbMetadata *metadata);
bool vdb_store_current(const VdbStore *store, const char *path);
bool vdb_file_stamp(VdbFile file, VdbFileStamp *stamp);
#ifdef _WIN32
uint64_t vdb_file_usn(VdbFile file, bool checkpoint);
#endif

/* Handles belong to one store and are used sequentially. Closing releases the lock. */
VdbFile vdb_file_open(const char *path, bool writable);
/* Resolve aliases when choosing the lock pathname for an existing file. */
char *vdb_file_real_path(const char *path);
VdbFile vdb_file_open_lock(const char *path);
VdbFile vdb_file_temporary(char *path_template);
bool vdb_file_lock(VdbFile file, bool exclusive);
bool vdb_file_info(VdbFile file, int64_t *length, bool *regular);
/* The read-only view retains the opened file independently of its handle. */
void *vdb_file_map_read(VdbFile file, size_t length);
void vdb_file_unmap(void *address, size_t length);
bool vdb_file_read_at(VdbFile file, unsigned char *bytes, size_t size, int64_t offset);
bool vdb_file_write_at(VdbFile file, const unsigned char *bytes, size_t size, int64_t offset);
bool vdb_file_truncate(VdbFile file, int64_t length);
bool vdb_file_sync(VdbFile file);
bool vdb_file_close(VdbFile file);
/* Publish the initialized header without replacing an existing database. */
bool vdb_file_publish(const char *temporary, const char *path);
/* Atomically replace a file with a completed sibling temporary file. */
bool vdb_file_replace(const char *temporary, const char *path);
/* Check the replacement target and preserve the file mode on POSIX. */
bool vdb_file_prepare_replacement(VdbFile source, VdbFile temporary, const char *path);
bool vdb_file_sync_directory(const char *path);
bool vdb_file_remove_temp(const char *path);

/* Consume a closed, synced sibling file. Only an exclusive publish collision
 * is safe to treat as a competing creator. A late error leaves the name
 * visible with uncertain durability. Never unlink the published file. */
static inline bool vdb_file_finish_create(const char *temporary, const char *path, bool *exists)
{
    if (!vdb_file_publish(temporary, path)) {
        int error = errno;
        if (exists) *exists = error == EEXIST;
        vdb_file_remove_temp(temporary);
        errno = error;
        return false;
    }
    bool removed = vdb_file_remove_temp(temporary);
    int error = errno;
    if (!vdb_file_sync_directory(path)) return false;
    if (!removed) errno = error;
    return removed;
}

#endif
