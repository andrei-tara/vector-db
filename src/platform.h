#ifndef VDB_PLATFORM_H
#define VDB_PLATFORM_H

#include <stdbool.h>
#include <stdio.h>

FILE *vdb_fopen(const char *path, const char *mode);
bool vdb_path_exists(const char *path);
bool vdb_monotonic_seconds(double *seconds);
/* Run independent tasks together, with a serial path if spawning fails. */
bool vdb_run_parallel(bool (*task)(void *), void *context,
                      bool (*other)(void *), void *other_context);

#ifdef _WIN32
wchar_t *vdb_wide_path(const char *path);
#endif

#endif
