#include "store_file.h"
#include "platform.h"

#include <errno.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <winioctl.h>

static bool win_error(DWORD code)
{
    switch (code) {
    case ERROR_FILE_NOT_FOUND:
    case ERROR_PATH_NOT_FOUND:
        errno = ENOENT;
        break;
    case ERROR_FILE_EXISTS:
    case ERROR_ALREADY_EXISTS:
        errno = EEXIST;
        break;
    case ERROR_ACCESS_DENIED:
    case ERROR_SHARING_VIOLATION:
        errno = EACCES;
        break;
    case ERROR_DISK_FULL:
    case ERROR_HANDLE_DISK_FULL:
        errno = ENOSPC;
        break;
    case ERROR_FILENAME_EXCED_RANGE:
        errno = ENAMETOOLONG;
        break;
    default:
        errno = EIO;
        break;
    }
    return false;
}

static VdbFile open_file(const char *path, DWORD access, DWORD disposition)
{
    wchar_t *wide = vdb_wide_path(path);
    if (wide == NULL) {
        return VDB_FILE_INVALID;
    }
    HANDLE file = CreateFileW(wide, access, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                              NULL, disposition, FILE_ATTRIBUTE_NORMAL, NULL);
    DWORD error = GetLastError();
    free(wide);
    if (file == INVALID_HANDLE_VALUE) {
        win_error(error);
    }
    return file;
}

VdbFile vdb_file_open(const char *path, bool writable)
{
    return open_file(path, GENERIC_READ | (writable ? GENERIC_WRITE : 0), OPEN_EXISTING);
}

char *vdb_file_real_path(const char *path)
{
    VdbFile file = vdb_file_open(path, false);
    if (file == VDB_FILE_INVALID) {
        return NULL;
    }
    DWORD length = GetFinalPathNameByHandleW(file, NULL, 0, FILE_NAME_NORMALIZED);
    wchar_t *wide = length == 0 || length > INT_MAX ? NULL : malloc((size_t)length * sizeof(*wide));
    DWORD written = wide == NULL ? 0 : GetFinalPathNameByHandleW(file, wide, length, FILE_NAME_NORMALIZED);
    vdb_file_close(file);
    char *utf8 = NULL;
    if (written != 0 && written < length) {
        int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, wide, -1, NULL, 0, NULL, NULL);
        utf8 = bytes > 0 ? malloc((size_t)bytes) : NULL;
        if (utf8 != NULL && WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, wide, -1,
                                                utf8, bytes, NULL, NULL) != bytes) {
            free(utf8);
            utf8 = NULL;
        }
    }
    free(wide);
    return utf8;
}

VdbFile vdb_file_open_lock(const char *path)
{
    return open_file(path, GENERIC_READ | GENERIC_WRITE, OPEN_ALWAYS);
}

VdbFile vdb_file_temporary(char *path_template)
{
    static const char digits[] = "0123456789abcdefghijklmnopqrstuvwxyz";
    char *suffix = path_template + strlen(path_template) - 6;
    static LONG sequence;
    for (unsigned attempt = 0; attempt < 128; ++attempt) {
        uint32_t value = GetCurrentProcessId() * UINT32_C(65537) +
                         (uint32_t)InterlockedIncrement(&sequence);
        for (size_t i = 0; i < 6; ++i) {
            suffix[i] = digits[value % 36];
            value /= 36;
        }
        VdbFile file = open_file(path_template, GENERIC_READ | GENERIC_WRITE, CREATE_NEW);
        if (file != VDB_FILE_INVALID || errno != EEXIST) {
            return file;
        }
    }
    return VDB_FILE_INVALID;
}

bool vdb_file_lock(VdbFile file, bool exclusive)
{
    /* Coordinate clients on the first header byte. Frame I/O and
       tail truncation stay outside the Win32 mandatory lock range. */
    OVERLAPPED position = {0};
    return LockFileEx(file, exclusive ? LOCKFILE_EXCLUSIVE_LOCK : 0, 0, 1, 0, &position) ||
           win_error(GetLastError());
}

/* Close the current set of journal reasons under our exclusive lock.
 * Otherwise NTFS can coalesce later writes with this writer's last change.
 * Only trust a positive, freshly checkpointed USN. Unsupported filesystems,
 * inactive journals and denied control requests use the log hash instead. */
uint64_t vdb_file_usn(VdbFile file, bool checkpoint)
{
    DWORD returned = 0;
    USN sequence = 0;
    if (checkpoint) {
        if (!DeviceIoControl(file, FSCTL_WRITE_USN_CLOSE_RECORD, NULL, 0,
                             &sequence, sizeof(sequence), &returned, NULL) ||
            returned != sizeof(sequence) || sequence <= 0) return 0;
    }
    union {
        USN_RECORD record;
        unsigned char buffer[4096];
    } info;
    if (!DeviceIoControl(file, FSCTL_READ_FILE_USN_DATA, NULL, 0, &info,
                         sizeof(info), &returned, NULL) ||
        returned < offsetof(USN_RECORD, FileName) || info.record.MajorVersion != 2 ||
        info.record.Usn <= 0 || (checkpoint && sequence != info.record.Usn)) return 0;
    return (uint64_t)info.record.Usn;
}

bool vdb_file_stamp(VdbFile file, VdbFileStamp *stamp)
{
    BY_HANDLE_FILE_INFORMATION info;
    FILE_BASIC_INFO times;
    if (!GetFileInformationByHandle(file, &info) ||
        !GetFileInformationByHandleEx(file, FileBasicInfo, &times, sizeof(times))) return false;
    stamp->device = info.dwVolumeSerialNumber;
    stamp->file = ((uint64_t)info.nFileIndexHigh << 32) | info.nFileIndexLow;
    stamp->size = ((uint64_t)info.nFileSizeHigh << 32) | info.nFileSizeLow;
    stamp->modified = (uint64_t)times.LastWriteTime.QuadPart;
    stamp->changed = (uint64_t)times.ChangeTime.QuadPart;
    return true;
}

bool vdb_file_info(VdbFile file, int64_t *length, bool *regular)
{
    *regular = GetFileType(file) == FILE_TYPE_DISK;
    *length = 0;
    if (!*regular) {
        return true;
    }
    LARGE_INTEGER size;
    if (!GetFileSizeEx(file, &size)) {
        return win_error(GetLastError());
    }
    *length = size.QuadPart;
    return true;
}

void *vdb_file_map_read(VdbFile file, size_t length)
{
    HANDLE mapping = CreateFileMappingW(file, NULL, PAGE_READONLY, 0, 0, NULL);
    if (mapping == NULL) {
        return NULL;
    }
    void *view = MapViewOfFile(mapping, FILE_MAP_READ, 0, 0, length);
    CloseHandle(mapping);
    return view;
}

void vdb_file_discard_pages(void *address, size_t length)
{
    /* The views are read-only file mappings. Windows can reclaim clean pages. */
    (void)address;
    (void)length;
}

void vdb_file_unmap(void *address, size_t length)
{
    (void)length;
    UnmapViewOfFile(address);
}

static bool seek_to(VdbFile file, int64_t offset)
{
    LARGE_INTEGER location;
    location.QuadPart = offset;
    return SetFilePointerEx(file, location, NULL, FILE_BEGIN) || win_error(GetLastError());
}

bool vdb_file_read_at(VdbFile file, unsigned char *bytes, size_t size, int64_t offset)
{
    if (!seek_to(file, offset)) {
        return false;
    }
    while (size != 0) {
        DWORD count;
        DWORD request = size > UINT32_MAX ? UINT32_MAX : (DWORD)size;
        if (!ReadFile(file, bytes, request, &count, NULL)) {
            return win_error(GetLastError());
        }
        if (count == 0) {
            return win_error(ERROR_HANDLE_EOF);
        }
        bytes += count;
        size -= count;
    }
    return true;
}

bool vdb_file_write_at(VdbFile file, const unsigned char *bytes, size_t size, int64_t offset)
{
    if (!seek_to(file, offset)) {
        return false;
    }
    while (size != 0) {
        DWORD count;
        DWORD request = size > UINT32_MAX ? UINT32_MAX : (DWORD)size;
        if (!WriteFile(file, bytes, request, &count, NULL)) {
            return win_error(GetLastError());
        }
        if (count == 0) {
            return win_error(ERROR_WRITE_FAULT);
        }
        bytes += count;
        size -= count;
    }
    return true;
}

bool vdb_file_truncate(VdbFile file, int64_t length)
{
    return seek_to(file, length) && (SetEndOfFile(file) || win_error(GetLastError()));
}

bool vdb_file_sync(VdbFile file)
{
    return FlushFileBuffers(file) || win_error(GetLastError());
}

bool vdb_file_close(VdbFile file)
{
    return CloseHandle(file) || win_error(GetLastError());
}

static bool move_file(const char *temporary, const char *path, DWORD flags)
{
    wchar_t *source = vdb_wide_path(temporary);
    if (source == NULL) {
        return false;
    }
    wchar_t *destination = vdb_wide_path(path);
    bool ok = destination != NULL &&
              (MoveFileExW(source, destination, flags) || win_error(GetLastError()));
    free(destination);
    free(source);
    return ok;
}

bool vdb_file_publish(const char *temporary, const char *path)
{
    return move_file(temporary, path, MOVEFILE_WRITE_THROUGH);
}

bool vdb_file_replace(const char *temporary, const char *path)
{
    return move_file(temporary, path, MOVEFILE_WRITE_THROUGH | MOVEFILE_REPLACE_EXISTING);
}

bool vdb_file_prepare_replacement(VdbFile source, VdbFile temporary, const char *path)
{
    (void)temporary;
    wchar_t *wide = vdb_wide_path(path);
    if (wide == NULL) {
        return false;
    }
    DWORD attributes = GetFileAttributesW(wide);
    free(wide);
    BY_HANDLE_FILE_INFORMATION info;
    return attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
           GetFileInformationByHandle(source, &info) && info.nNumberOfLinks == 1;
}

bool vdb_file_sync_directory(const char *path)
{
    (void)path;
    /* The Windows replace operation already requests MOVEFILE_WRITE_THROUGH. */
    return true;
}

bool vdb_file_remove_temp(const char *path)
{
    wchar_t *wide = vdb_wide_path(path);
    if (wide == NULL) {
        return false;
    }
    BOOL removed = DeleteFileW(wide);
    DWORD error = GetLastError();
    free(wide);
    return removed || error == ERROR_FILE_NOT_FOUND || win_error(error);
}
