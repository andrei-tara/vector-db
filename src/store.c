#include "vdb.h"

#include <errno.h>
#include <fcntl.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { HEADER_SIZE = 16, FRAME_OVERHEAD = 16 };
static const unsigned char MAGIC[8] = {'V', 'D', 'B', 'L', 'O', 'G', 1, 0};

_Static_assert(sizeof(float) == 4 && FLT_RADIX == 2 && FLT_MANT_DIG == 24 &&
                   FLT_MAX_EXP == 128,
               "The disk format requires IEEE 754 binary32 floats.");

struct VdbStore {
    VdbData data;
    int fd;
    size_t capacity;
    off_t end;
    bool writable;
    bool failed;
    bool incomplete_tail;
};

static uint64_t unpack(const unsigned char *bytes, size_t length)
{
    uint64_t value = 0;
    for (size_t i = 0; i < length; ++i) {
        value |= (uint64_t)bytes[i] << (8 * i);
    }
    return value;
}

static void pack(unsigned char *bytes, size_t length, uint64_t value)
{
    for (size_t i = 0; i < length; ++i) {
        bytes[i] = (unsigned char)(value >> (8 * i));
    }
}

static float unpack_float(const unsigned char *bytes)
{
    uint32_t bits = (uint32_t)unpack(bytes, 4);
    float value;
    memcpy(&value, &bits, sizeof(value));
    return value;
}

static uint32_t checksum(const unsigned char *bytes, size_t length)
{
    uint32_t crc = UINT32_MAX;
    for (size_t i = 0; i < length; ++i) {
        crc ^= bytes[i];
        for (unsigned bit = 0; bit < 8; ++bit) {
            uint32_t mask = 0U - (crc & 1U);
            crc = (crc >> 1) ^ (UINT32_C(0xedb88320) & mask);
        }
    }
    return ~crc;
}

static bool lock_file(int fd, short type)
{
    struct flock lock = {.l_type = type, .l_whence = SEEK_SET};
    int status;
    do {
        status = fcntl(fd, F_SETLKW, &lock);
    } while (status == -1 && errno == EINTR);
    return status == 0;
}

static bool read_at(int fd, unsigned char *bytes, size_t size, off_t offset)
{
    size_t done = 0;
    while (done < size) {
        ssize_t count = pread(fd, bytes + done, size - done, offset + (off_t)done);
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

static bool write_at(int fd, const unsigned char *bytes, size_t size, off_t offset)
{
    size_t done = 0;
    while (done < size) {
        ssize_t count = pwrite(fd, bytes + done, size - done, offset + (off_t)done);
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

static bool sys_error(const char *action)
{
    perror(action);
    return false;
}

bool vdb_store_init(const char *path, size_t dimensions)
{
    if (dimensions == 0 || dimensions > VDB_MAX_DIMENSIONS) {
        fputs("Invalid vector dimension.\n", stderr);
        return false;
    }
    static const char suffix[] = ".tmp.XXXXXX";
    size_t length = strlen(path);
    if (length > SIZE_MAX - sizeof(suffix)) {
        fputs("Database path is too long.\n", stderr);
        return false;
    }
    char *temporary = malloc(length + sizeof(suffix));
    if (temporary == NULL) {
        return sys_error("Allocate temporary path");
    }
    memcpy(temporary, path, length);
    memcpy(temporary + length, suffix, sizeof(suffix));
    int fd = mkstemp(temporary);
    if (fd == -1) {
        free(temporary);
        return sys_error("Create database header");
    }

    unsigned char header[HEADER_SIZE];
    memcpy(header, MAGIC, sizeof(MAGIC));
    pack(header + 8, 4, dimensions);
    pack(header + 12, 4, checksum(header, 12));

    bool ok = write_at(fd, header, sizeof(header), 0) && fsync(fd) == 0;
    if (!ok) {
        sys_error("Write database header");
    }
    if (close(fd) == -1) {
        ok = sys_error("Close database header");
    }
    if (ok && link(temporary, path) == -1) {
        ok = sys_error("Create database");
    }
    if (unlink(temporary) == -1) {
        sys_error("Remove temporary header");
    }
    free(temporary);
    return ok;
}

static bool reserve_rows(VdbStore *store, size_t capacity)
{
    if (capacity <= store->capacity) {
        return true;
    }
    size_t width = store->data.dimensions * sizeof(float);
    if (capacity > SIZE_MAX / width || capacity > SIZE_MAX / sizeof(uint64_t)) {
        fputs("Database exceeds addressable memory.\n", stderr);
        return false;
    }

    void *ids = realloc(store->data.ids, capacity * sizeof(uint64_t));
    if (ids == NULL) {
        return sys_error("Allocate vector IDs");
    }
    store->data.ids = ids;

    void *tags = realloc(store->data.tags, capacity * sizeof(uint32_t));
    if (tags == NULL) {
        return sys_error("Allocate vector tags");
    }
    store->data.tags = tags;

    void *vectors = realloc(store->data.vectors, capacity * width);
    if (vectors == NULL) {
        return sys_error("Allocate vectors");
    }
    store->data.vectors = vectors;
    store->capacity = capacity;
    return true;
}

static size_t frame_size(const VdbStore *store)
{
    return FRAME_OVERHEAD + 4 * store->data.dimensions;
}

static bool load_rows(VdbStore *store, size_t count)
{
    if (count == 0) {
        return true;
    }
    if (!reserve_rows(store, count)) {
        return false;
    }
    unsigned char frame[FRAME_OVERHEAD + 4 * VDB_MAX_DIMENSIONS];
    size_t size = frame_size(store);
    off_t offset = HEADER_SIZE;

    for (size_t row = 0; row < count; ++row) {
        if (!read_at(store->fd, frame, size, offset)) {
            return sys_error("Read vector frame");
        }
        if (unpack(frame + size - 4, 4) != checksum(frame, size - 4)) {
            fprintf(stderr, "Invalid checksum in vector record %zu.\n", row + 1);
            return false;
        }
        store->data.ids[row] = unpack(frame, 8);
        store->data.tags[row] = (uint32_t)unpack(frame + 8, 4);
        for (size_t axis = 0; axis < store->data.dimensions; ++axis) {
            float value = unpack_float(frame + 12 + axis * 4);
            if (!isfinite(value)) {
                fprintf(stderr, "Non-finite component in vector record %zu.\n", row + 1);
                return false;
            }
            store->data.vectors[row * store->data.dimensions + axis] = value;
        }
        offset += (off_t)size;
    }
    store->data.count = count;
    store->end = offset;
    return true;
}

static bool read_database(VdbStore *store)
{
    struct stat info;
    if (fstat(store->fd, &info) == -1) {
        return sys_error("Inspect database");
    }
    if (!S_ISREG(info.st_mode) || info.st_size < HEADER_SIZE) {
        fputs("Expected a vector database file with a complete header.\n", stderr);
        return false;
    }
    unsigned char header[HEADER_SIZE];
    if (!read_at(store->fd, header, sizeof(header), 0)) {
        return sys_error("Read database header");
    }
    uint64_t dimensions = unpack(header + 8, 4);
    if (memcmp(header, MAGIC, sizeof(MAGIC)) != 0 ||
        unpack(header + 12, 4) != checksum(header, 12) ||
        dimensions == 0 || dimensions > VDB_MAX_DIMENSIONS) {
        fputs("Invalid vector database header.\n", stderr);
        return false;
    }
    store->data.dimensions = (size_t)dimensions;
    uintmax_t payload = (uintmax_t)(info.st_size - HEADER_SIZE);
    uintmax_t count = payload / frame_size(store);
    if (count > SIZE_MAX) {
        fputs("Database has too many records.\n", stderr);
        return false;
    }
    store->end = HEADER_SIZE;
    store->incomplete_tail = payload % frame_size(store) != 0;
    return load_rows(store, (size_t)count);
}

VdbStore *vdb_store_open(const char *path, bool writable)
{
    int fd = open(path, (writable ? O_RDWR : O_RDONLY) | O_NONBLOCK);
    if (fd == -1) {
        sys_error("Open vector database");
        return NULL;
    }
    if (!lock_file(fd, writable ? F_WRLCK : F_RDLCK)) {
        sys_error("Lock vector database");
        close(fd);
        return NULL;
    }
    VdbStore *store = calloc(1, sizeof(*store));
    if (store == NULL) {
        sys_error("Allocate store");
        close(fd);
        return NULL;
    }
    store->fd = fd;
    store->writable = writable;
    if (!read_database(store)) {
        vdb_store_close(store);
        return NULL;
    }
    return store;
}

const VdbData *vdb_store_data(const VdbStore *store)
{
    return &store->data;
}

bool vdb_store_add(VdbStore *store, uint64_t id, uint32_t tag, const float *vector)
{
    if (!store->writable || store->failed) {
        fputs("Open a writable store before adding rows.\n", stderr);
        return false;
    }
    size_t row = store->data.count;
    for (size_t i = 0; i < row; ++i) {
        if (store->data.ids[i] == id) {
            fputs("Vector ID already exists.\n", stderr);
            return false;
        }
    }
    unsigned char frame[FRAME_OVERHEAD + 4 * VDB_MAX_DIMENSIONS];
    size_t size = frame_size(store);
    pack(frame, 8, id);
    pack(frame + 8, 4, tag);
    for (size_t axis = 0; axis < store->data.dimensions; ++axis) {
        if (!isfinite(vector[axis])) {
            fputs("Vector components must be finite.\n", stderr);
            return false;
        }
        uint32_t bits;
        memcpy(&bits, &vector[axis], sizeof(bits));
        pack(frame + 12 + axis * 4, 4, bits);
    }
    pack(frame + size - 4, 4, checksum(frame, size - 4));

    if (row > (SIZE_MAX - 16) / 2) {
        fputs("Database has too many records.\n", stderr);
        return false;
    }
    if (row == store->capacity && !reserve_rows(store, 2 * row + 16)) {
        return false;
    }
    if ((uintmax_t)store->end > (uintmax_t)INT64_MAX - size) {
        fputs("Database exceeds the file size limit.\n", stderr);
        return false;
    }
    if ((store->incomplete_tail && ftruncate(store->fd, store->end) == -1) ||
        !write_at(store->fd, frame, size, store->end) ||
        fsync(store->fd) == -1) {
        store->failed = true;
        return sys_error("Append vector record");
    }
    store->data.ids[row] = id;
    store->data.tags[row] = tag;
    for (size_t axis = 0; axis < store->data.dimensions; ++axis) {
        store->data.vectors[row * store->data.dimensions + axis] =
            unpack_float(frame + 12 + axis * 4);
    }
    store->data.count++;
    store->end += (off_t)size;
    store->incomplete_tail = false;
    return true;
}

void vdb_store_close(VdbStore *store)
{
    close(store->fd);
    free(store->data.ids);
    free(store->data.tags);
    free(store->data.vectors);
    free(store);
}
