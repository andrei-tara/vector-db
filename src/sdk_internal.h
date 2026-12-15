#ifndef VDB_SDK_INTERNAL_H
#define VDB_SDK_INTERNAL_H

/* Coordinate file locks among threads in this process as well as processes. */
void vdb_sdk_lock_files(void);
void vdb_sdk_unlock_files(void);

#endif
