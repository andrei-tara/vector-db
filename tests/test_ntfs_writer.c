/* White-box test: count actual log reads and simulate colliding timestamps
 * without changing the Windows clock, the file journal or SDK exports. */
#include "store_file.h"
#include <inttypes.h>
#include <stdio.h>
#include <windows.h>

static size_t reads;

static bool counted_read(VdbFile file, unsigned char *bytes, size_t size, int64_t offset)
{
    ++reads;
    return vdb_file_read_at(file, bytes, size, offset);
}

#define vdb_file_read_at counted_read
#include "../src/store.c"
#undef vdb_file_read_at

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "line %d: %s failed (Win32 %lu)\n", __LINE__, #expr, GetLastError()); \
    return 1; \
} } while (0)

int main(void)
{
    const char *path = "journal-test.vdb";
    const float v[] = {1, 2};
    CHECK(vdb_store_init(path, 2));
    VdbStore *store = vdb_store_resume(NULL, path);
    CHECK(store);
    wchar_t filesystem[64];
    CHECK(GetVolumeInformationByHandleW(store->fd, NULL, 0, NULL, NULL, NULL, filesystem, 64));
    CHECK(_wcsicmp(filesystem, L"NTFS") == 0);
    CHECK(vdb_store_add(store, 1, 0, v));
    store = vdb_store_pause(store);
    CHECK(store);
    printf("NTFS checkpoint USN=%" PRIu64 "\n", store->usn);
    CHECK(store->usn > 0);

    reads = 0;
    store = vdb_store_resume(store, path);
    CHECK(store);
    printf("NTFS unchanged resume log reads=%zu\n", reads);
    CHECK(reads == 0);
    CHECK(vdb_store_add(store, 2, 0, v));
    store = vdb_store_pause(store);
    CHECK(store && store->usn);

    /* Force journal unavailability and require an actual fingerprint read. */
    store->usn = 0;
    reads = 0;
    store = vdb_store_resume(store, path);
    CHECK(store && reads > 0);
    printf("NTFS fallback log reads=%zu\n", reads);
    CHECK(vdb_store_add(store, 3, 0, v));
    store = vdb_store_pause(store);
    CHECK(store && store->usn);

    VdbFile file = vdb_file_open(path, true);
    CHECK(file != VDB_FILE_INVALID);
    unsigned char byte;
    CHECK(vdb_file_read_at(file, &byte, 1, store->end - 1));
    byte ^= 1;
    CHECK(vdb_file_write_at(file, &byte, 1, store->end - 1));
    CHECK(vdb_file_sync(file) && vdb_file_close(file));
    file = vdb_file_open(path, false);
    CHECK(file != VDB_FILE_INVALID);
    VdbFileStamp now;
    CHECK(vdb_file_stamp(file, &now));
    CHECK(now.device == store->stamp.device && now.file == store->stamp.file &&
          now.size == store->stamp.size);
    uint64_t changed = vdb_file_usn(file, false);
    CHECK(vdb_file_close(file));
    printf("NTFS same-size rewrite USN=%" PRIu64 " -> %" PRIu64 "\n", store->usn, changed);
    CHECK(changed && changed != store->usn);
    store->stamp = now;
    reads = 0;
    CHECK(vdb_store_resume(store, path) == NULL);
    CHECK(reads > 0);
    puts("NTFS changed record rejected");
    CHECK(remove(path) == 0);
    return 0;
}
