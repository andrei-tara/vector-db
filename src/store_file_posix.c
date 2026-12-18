#if defined(__APPLE__) && !defined(_DARWIN_C_SOURCE)
#define _DARWIN_C_SOURCE
#endif
#if defined(__linux__) && !defined(_DEFAULT_SOURCE)
#define _DEFAULT_SOURCE
#endif
#ifndef _XOPEN_SOURCE
#define _XOPEN_SOURCE 700
#endif

#include "store_file.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

_Static_assert(sizeof(off_t) >= sizeof(int64_t), "64-bit file offsets are required.");

VdbFile vdb_file_open(const char *path, bool writable)
{
    return open(path, (writable ? O_RDWR : O_RDONLY) | O_NONBLOCK);
}

char *vdb_file_real_path(const char *path)
{
    return realpath(path, NULL);
}

VdbFile vdb_file_open_lock(const char *path)
{
    return open(path, O_RDWR | O_CREAT | O_NONBLOCK, 0600);
}

VdbFile vdb_file_temporary(char *path_template)
{
    return mkstemp(path_template);
}

bool vdb_file_stamp(VdbFile fd, VdbFileStamp *stamp)
{
    struct stat info;
    if (fstat(fd, &info) != 0 || !S_ISREG(info.st_mode)) return false;
#ifdef __APPLE__
    struct timespec m = info.st_mtimespec, c = info.st_ctimespec;
#else
    struct timespec m = info.st_mtim, c = info.st_ctim;
#endif
    stamp->device = info.st_dev;
    stamp->file = info.st_ino;
    stamp->size = (uint64_t)info.st_size;
    stamp->modified = (uint64_t)m.tv_sec * 1000000000 + m.tv_nsec;
    stamp->changed = (uint64_t)c.tv_sec * 1000000000 + c.tv_nsec;
    return true;
}

bool vdb_file_info(VdbFile fd, int64_t *length, bool *regular)
{
    struct stat info;
    if (fstat(fd, &info) != 0) {
        return false;
    }
    *length = (int64_t)info.st_size;
    *regular = S_ISREG(info.st_mode);
    return true;
}

void *vdb_file_map_read(VdbFile fd, size_t length)
{
    void *view = mmap(NULL, length, PROT_READ, MAP_PRIVATE, fd, 0);
    return view == MAP_FAILED ? NULL : view;
}

void vdb_file_discard_pages(void *address, size_t length)
{
#ifdef MADV_DONTNEED
    (void)madvise(address, length, MADV_DONTNEED);
#else
    (void)posix_madvise(address, length, POSIX_MADV_DONTNEED);
#endif
}

void vdb_file_unmap(void *address, size_t length)
{
    munmap(address, length);
}

bool vdb_file_lock(VdbFile fd, bool exclusive)
{
    struct flock lock = {.l_type = exclusive ? F_WRLCK : F_RDLCK, .l_whence = SEEK_SET};
    int status;
    do {
        status = fcntl(fd, F_SETLKW, &lock);
    } while (status == -1 && errno == EINTR);
    return status == 0;
}

bool vdb_file_read_at(VdbFile fd, unsigned char *bytes, size_t size, int64_t offset)
{
    size_t done = 0;
    while (done < size) {
        ssize_t count = pread(fd, bytes + done, size - done, (off_t)(offset + (int64_t)done));
        if (count < 0 && errno == EINTR) {
            continue;
        }
        if (count <= 0) {
            if (count == 0) {
                errno = EIO;
            }
            return false;
        }
        done += (size_t)count;
    }
    return true;
}

bool vdb_file_write_at(VdbFile fd, const unsigned char *bytes, size_t size, int64_t offset)
{
    size_t done = 0;
    while (done < size) {
        ssize_t count = pwrite(fd, bytes + done, size - done, (off_t)(offset + (int64_t)done));
        if (count < 0 && errno == EINTR) {
            continue;
        }
        if (count <= 0) {
            if (count == 0) {
                errno = EIO;
            }
            return false;
        }
        done += (size_t)count;
    }
    return true;
}

bool vdb_file_truncate(VdbFile fd, int64_t length)
{
    return ftruncate(fd, (off_t)length) == 0;
}

bool vdb_file_sync(VdbFile fd)
{
    return fsync(fd) == 0;
}

bool vdb_file_close(VdbFile fd)
{
    return close(fd) == 0;
}

bool vdb_file_publish(const char *temporary, const char *path)
{
    return link(temporary, path) == 0;
}

bool vdb_file_replace(const char *temporary, const char *path)
{
    return rename(temporary, path) == 0;
}

bool vdb_file_prepare_replacement(VdbFile source, VdbFile temporary, const char *path)
{
    struct stat named, opened;
    return lstat(path, &named) == 0 && fstat(source, &opened) == 0 &&
           S_ISREG(named.st_mode) && named.st_dev == opened.st_dev && named.st_ino == opened.st_ino &&
           named.st_nlink == 1 && fchmod(temporary, named.st_mode & 0777) == 0;
}

bool vdb_file_sync_directory(const char *path)
{
    const char *slash = strrchr(path, '/');
    size_t length = slash == NULL ? 1 : (size_t)(slash - path) + 1;
    char *directory = malloc(length + 1);
    if (directory == NULL) {
        return false;
    }
    memcpy(directory, slash == NULL ? "." : path, length);
    directory[length] = '\0';
    int fd = open(directory, O_RDONLY);
    free(directory);
    if (fd < 0) {
        return false;
    }
    bool ok = fsync(fd) == 0;
    return close(fd) == 0 && ok;
}

bool vdb_file_remove_temp(const char *path)
{
    return unlink(path) == 0;
}
