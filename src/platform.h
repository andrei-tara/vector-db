#ifndef VDB_PLATFORM_H
#define VDB_PLATFORM_H

#include <stdbool.h>
#include <stdio.h>

FILE *vdb_fopen(const char *path, const char *mode);
bool vdb_path_exists(const char *path);
bool vdb_monotonic_seconds(double *seconds);

#ifdef _WIN32
wchar_t *vdb_wide_path(const char *path);
#endif

#endif
