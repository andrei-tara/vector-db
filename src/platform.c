#include "platform.h"

#include <errno.h>
#include <stdlib.h>

typedef struct {
    bool (*task)(void *);
    void *context;
    bool result;
} ParallelWork;

#ifdef _WIN32

#include <fcntl.h>
#include <io.h>
#include <process.h>
#include <share.h>
#include <string.h>
#include <sys/stat.h>
#include <windows.h>

static unsigned __stdcall run_work(void *arg)
{
    ParallelWork *work = arg;
    work->result = work->task(work->context);
    return 0;
}

bool vdb_run_parallel(bool (*task)(void *), void *context,
                      bool (*other)(void *), void *other_context)
{
    ParallelWork work = {.task = task, .context = context};
    HANDLE thread = (HANDLE)_beginthreadex(NULL, 0, run_work, &work, 0, NULL);
    if (thread == NULL) {
        return task(context) && other(other_context);
    }
    bool result = other(other_context);
    if (WaitForSingleObject(thread, INFINITE) != WAIT_OBJECT_0) {
        abort();
    }
    CloseHandle(thread);
    return work.result && result;
}

wchar_t *vdb_wide_path(const char *path)
{
    int length = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path, -1, NULL, 0);
    if (length == 0) {
        errno = EINVAL;
        return NULL;
    }
    wchar_t *wide = malloc((size_t)length * sizeof(*wide));
    if (wide == NULL) {
        return NULL;
    }
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path, -1, wide, length) == 0) {
        free(wide);
        errno = EINVAL;
        return NULL;
    }
    return wide;
}

FILE *vdb_fopen(const char *path, const char *mode)
{
    wchar_t *wide = vdb_wide_path(path);
    if (wide == NULL) {
        return NULL;
    }
    FILE *file = NULL;
    if (strcmp(mode, "wx") == 0) {
        int fd;
        errno_t error = _wsopen_s(&fd, wide, _O_CREAT | _O_EXCL | _O_WRONLY | _O_TEXT | _O_NOINHERIT,
                                  _SH_DENYNO, _S_IREAD | _S_IWRITE);
        if (error != 0) {
            errno = error;
        } else {
            file = _fdopen(fd, "w");
            if (file == NULL) {
                int saved = errno;
                _close(fd);
                errno = saved;
            }
        }
    } else {
        errno_t error = _wfopen_s(&file, wide, strcmp(mode, "rb") == 0 ? L"rb" : L"r");
        if (error != 0) {
            errno = error;
        }
    }
    free(wide);
    return file;
}

bool vdb_path_exists(const char *path)
{
    wchar_t *wide = vdb_wide_path(path);
    if (wide == NULL) {
        return false;
    }
    DWORD attributes = GetFileAttributesW(wide);
    DWORD error = GetLastError();
    free(wide);
    if (attributes != INVALID_FILE_ATTRIBUTES) {
        return true;
    }
    errno = error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND ? ENOENT : EACCES;
    return false;
}

bool vdb_monotonic_seconds(double *seconds)
{
    LARGE_INTEGER counter;
    LARGE_INTEGER frequency;
    if (!QueryPerformanceFrequency(&frequency) || !QueryPerformanceCounter(&counter)) {
        errno = EIO;
        return false;
    }
    *seconds = (double)counter.QuadPart / (double)frequency.QuadPart;
    return true;
}

#else

#include <pthread.h>
#include <sys/stat.h>
#include <time.h>

static void *run_work(void *arg)
{
    ParallelWork *work = arg;
    work->result = work->task(work->context);
    return NULL;
}

bool vdb_run_parallel(bool (*task)(void *), void *context,
                      bool (*other)(void *), void *other_context)
{
    ParallelWork work = {.task = task, .context = context};
    pthread_t thread;
    if (pthread_create(&thread, NULL, run_work, &work) != 0) {
        return task(context) && other(other_context);
    }
    bool result = other(other_context);
    if (pthread_join(thread, NULL) != 0) {
        abort();
    }
    return work.result && result;
}

FILE *vdb_fopen(const char *path, const char *mode)
{
    return fopen(path, mode);
}

bool vdb_path_exists(const char *path)
{
    struct stat info;
    return lstat(path, &info) == 0;
}

bool vdb_monotonic_seconds(double *seconds)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        return false;
    }
    *seconds = (double)now.tv_sec + (double)now.tv_nsec / 1000000000.0;
    return true;
}

#endif
