#include "vdb.h"
#include "store_file.h"
#include "encoding.h"
#include "log_hash.h"
#include "platform.h"

#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(__aarch64__) && defined(__ARM_FEATURE_CRC32)
#include <arm_acle.h>
#define VDB_NATIVE_CRC32 1
#else
#define VDB_NATIVE_CRC32 0
#endif

#if defined(_WIN32) || (defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__)
#define VDB_NATIVE_FLOAT_ORDER 1
#else
#define VDB_NATIVE_FLOAT_ORDER 0
#endif

/* Rapid same-size writes can share Windows file timestamps. Exercise the
 * same conservative path in the POSIX writer regression target. */
#if defined(_WIN32) || defined(VDB_VERIFY_WRITER_LOG)
#define VDB_CHECK_WRITER_HASH 1
#else
#define VDB_CHECK_WRITER_HASH 0
#endif

enum { HEADER_SIZE = 16, FRAME_OVERHEAD = 16, LOG_READ_BUFFER = 64 * 1024 };
static const unsigned char MAGIC[8] = {'V', 'D', 'B', 'L', 'O', 'G', 1, 0};

_Static_assert(sizeof(float) == 4 && FLT_RADIX == 2 && FLT_MANT_DIG == 24 &&
                   FLT_MAX_EXP == 128,
               "The disk format requires IEEE 754 binary32 floats.");
_Static_assert(LOG_READ_BUFFER >= FRAME_OVERHEAD + 4 * VDB_MAX_DIMENSIONS,
               "A read block must hold at least one complete frame.");

typedef struct {
    uint32_t seed;
#if !VDB_NATIVE_CRC32
    uint32_t slices[8][256];
#endif
} Crc32;

/* A builder may reserve unpublished rows at the end of a private buffer.
 * Snapshots own their counts independently. Never recycle a reserved range,
 * even if decoding, graph construction or adoption fails. */
typedef struct {
    size_t references, used;
} RowBlock;

#ifdef _WIN32
#include <windows.h>
static SRWLOCK rows_lock = SRWLOCK_INIT;
static void lock_rows(void) { AcquireSRWLockExclusive(&rows_lock); }
static void unlock_rows(void) { ReleaseSRWLockExclusive(&rows_lock); }
#else
#include <pthread.h>
static pthread_mutex_t rows_lock = PTHREAD_MUTEX_INITIALIZER;
static void lock_rows(void) { pthread_mutex_lock(&rows_lock); }
static void unlock_rows(void) { pthread_mutex_unlock(&rows_lock); }
#endif

struct VdbStore {
    VdbData data;
    Crc32 crc32;
    VdbFile fd;
    size_t capacity;
    void *vector_buffer;
    RowBlock *rows;
    VdbLogHash midpoint;
    void *layout_map;
    size_t layout_length;
    int64_t end;
    uint64_t fingerprint;
    size_t prefix_rows;
    uint64_t prefix_fingerprint;
    bool mapped_ids;
    bool metadata_only;
    bool writable;
    bool failed;
    bool incomplete_tail;
    VdbFileStamp stamp;
#ifdef _WIN32
    uint64_t usn;
#endif
    VdbLogHash writer_hash;
    uint64_t *slots;
    size_t slot_count;
    bool has_zero;
};

static void crc32_init(Crc32 *table)
{
    table->seed = UINT32_MAX;
#if !VDB_NATIVE_CRC32
    /* Reflected IEEE CRC-32, as used by existing VDBLOG records. */
    for (uint32_t value = 0; value < 256; ++value) {
        uint32_t crc = value;
        for (unsigned bit = 0; bit < 8; ++bit) {
            uint32_t mask = 0U - (crc & 1U);
            crc = (crc >> 1) ^ (UINT32_C(0xedb88320) & mask);
        }
        table->slices[0][value] = crc;
    }
    for (size_t slice = 1; slice < 8; ++slice) {
        for (size_t value = 0; value < 256; ++value) {
            uint32_t crc = table->slices[slice - 1][value];
            table->slices[slice][value] = (crc >> 8) ^ table->slices[0][(uint8_t)crc];
        }
    }
#endif
}

static uint32_t checksum(const Crc32 *table, const unsigned char *bytes, size_t length)
{
    uint32_t crc = table->seed;
#if VDB_NATIVE_CRC32
    /* Use the IEEE CRC32 instructions. CRC32C uses another polynomial. */
    while (length >= 8) {
        crc = __crc32d(crc, vdb_unpack_le(bytes, 8));
        bytes += 8;
        length -= 8;
    }
    if (length >= 4) {
        crc = __crc32w(crc, (uint32_t)vdb_unpack_le(bytes, 4));
        bytes += 4;
        length -= 4;
    }
    for (size_t i = 0; i < length; ++i) {
        crc = __crc32b(crc, bytes[i]);
    }
#else
    while (length >= 8) {
        uint32_t first = crc ^ (uint32_t)vdb_unpack_le(bytes, 4);
        uint32_t second = (uint32_t)vdb_unpack_le(bytes + 4, 4);
        crc = table->slices[7][(uint8_t)first] ^ table->slices[6][(uint8_t)(first >> 8)] ^
              table->slices[5][(uint8_t)(first >> 16)] ^ table->slices[4][first >> 24] ^
              table->slices[3][(uint8_t)second] ^ table->slices[2][(uint8_t)(second >> 8)] ^
              table->slices[1][(uint8_t)(second >> 16)] ^ table->slices[0][second >> 24];
        bytes += 8;
        length -= 8;
    }
    for (size_t i = 0; i < length; ++i) {
        crc = (crc >> 8) ^ table->slices[0][(uint8_t)(crc ^ bytes[i])];
    }
#endif
    return ~crc;
}

static bool sys_error(const char *action)
{
    perror(action);
    return false;
}

bool vdb_store_init(const char *path, size_t dimensions)
{
    return vdb_store_create(path, dimensions, NULL);
}

bool vdb_store_create(const char *path, size_t dimensions, bool *exists)
{
    if (exists) *exists = false;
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
    VdbFile fd = vdb_file_temporary(temporary);
    if (fd == VDB_FILE_INVALID) {
        free(temporary);
        return sys_error("Create database header");
    }

    unsigned char header[HEADER_SIZE];
    Crc32 table;
    crc32_init(&table);
    memcpy(header, MAGIC, sizeof(MAGIC));
    vdb_pack_le(header + 8, 4, dimensions);
    vdb_pack_le(header + 12, 4, checksum(&table, header, 12));

    bool ok = vdb_file_write_at(fd, header, sizeof(header), 0) && vdb_file_sync(fd);
    if (!ok) {
        sys_error("Write database header");
    }
    if (!vdb_file_close(fd)) {
        ok = sys_error("Close database header");
    }
    if (ok) {
        if (!vdb_file_finish_create(temporary, path, exists)) ok = sys_error("Create database");
    } else {
        vdb_file_remove_temp(temporary);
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

    /* Match the cache-line alignment of mapped layouts. In particular, a
     * 96-float row should touch six cache lines, even after a live refresh.
     * Keep the allocation base for portable free on every platform. */
    enum { CACHE_LINE = 64 };
    size_t padding = width % CACHE_LINE ? 0 : CACHE_LINE - 1;
    if (capacity * width > SIZE_MAX - padding) return false;
    unsigned char *buffer = malloc(capacity * width + padding);
    if (!buffer) return sys_error("Allocate vectors");
    size_t shift = (CACHE_LINE - (uintptr_t)buffer % CACHE_LINE) & padding;
    if (store->vector_buffer) {
        memcpy(buffer + shift, store->data.vectors, store->data.count * width);
        free(store->vector_buffer);
    }
    store->vector_buffer = buffer;
    store->data.vectors = (float *)(void *)(buffer + shift);
    store->capacity = capacity;
    return true;
}

/* Only verified growth takes this path. The previous snapshot pins the
 * arrays until the new reference is acquired. A stale branch, a mapped
 * layout or a full block needs a fresh, independently owned allocation. */
static bool reserve_growth(VdbStore *store, const VdbStore *old, size_t count, size_t limit)
{
    if (old->rows && count <= old->capacity) {
        lock_rows();
        if (old->rows->used == old->data.count) {
            store->rows = old->rows;
            store->rows->used = count;
            ++store->rows->references;
        }
        unlock_rows();
        if (store->rows) {
            store->data = old->data;
            store->capacity = old->capacity;
            store->vector_buffer = old->vector_buffer;
            return true;
        }
    }

    size_t spare = limit - (count - old->data.count);
    if (spare > count) spare = count;
    if (spare && spare <= SIZE_MAX - count && reserve_rows(store, count + spare)) {
        store->rows = malloc(sizeof(*store->rows));
        if (store->rows) *store->rows = (RowBlock){.references = 1, .used = count};
        return true;
    }
    return reserve_rows(store, count);
}

static size_t frame_size(const VdbStore *store)
{
    return FRAME_OVERHEAD + 4 * store->data.dimensions;
}

/* Writers retain only a set of IDs. Zero denotes a free slot and is
 * tracked separately so the entire uint64_t range remains usable. */
static size_t id_slot(const uint64_t *slots, size_t capacity, uint64_t id)
{
    uint64_t hash = id;
    hash = (hash ^ (hash >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
    hash = (hash ^ (hash >> 27)) * UINT64_C(0x94d049bb133111eb);
    size_t pos = (size_t)(hash ^ (hash >> 31)) & (capacity - 1);
    while (slots[pos] && slots[pos] != id) pos = (pos + 1) & (capacity - 1);
    return pos;
}

static bool reserve_ids(VdbStore *store, size_t rows)
{
    if (rows <= store->slot_count / 2) return true;
    size_t capacity = 16;
    while (capacity / 2 < rows) {
        if (capacity > SIZE_MAX / sizeof(uint64_t) / 2) return false;
        capacity *= 2;
    }
    uint64_t *slots = calloc(capacity, sizeof(*slots));
    if (!slots) return false;
    for (size_t i = 0; i < store->slot_count; ++i) {
        uint64_t id = store->slots[i];
        if (id) slots[id_slot(slots, capacity, id)] = id;
    }
    free(store->slots);
    store->slots = slots;
    store->slot_count = capacity;
    return true;
}

static bool decode_frame(VdbStore *store, const unsigned char *frame, size_t size, size_t row)
{
    if (vdb_unpack_le(frame + size - 4, 4) != checksum(&store->crc32, frame, size - 4)) {
        fprintf(stderr, "Invalid checksum in vector record %zu.\n", row + 1);
        return false;
    }
    uint64_t id = vdb_unpack_le(frame, 8);
    float *vector = NULL;
    if (store->writable) {
        if (id) store->slots[id_slot(store->slots, store->slot_count, id)] = id;
        else store->has_zero = true;
    } else if (!store->metadata_only) {
        store->data.ids[row] = id;
        store->data.tags[row] = (uint32_t)vdb_unpack_le(frame + 8, 4);
        vector = store->data.vectors + row * store->data.dimensions;
    }
    const unsigned char *encoded = frame + 12;
    const uint32_t exponent = UINT32_C(0x7f800000);
    uint32_t nonfinite = 0;
    /* Accumulate the check so the compiler can decode several floats at once. */
    for (size_t axis = 0; axis < store->data.dimensions; ++axis) {
        uint32_t bits;
#if VDB_NATIVE_FLOAT_ORDER
        memcpy(&bits, encoded + axis * 4, sizeof(bits));
#else
        bits = (uint32_t)vdb_unpack_le(encoded + axis * 4, 4);
        if (vector) memcpy(vector + axis, &bits, sizeof(bits));
#endif
        nonfinite |= (bits & exponent) == exponent;
    }
    if (nonfinite != 0) {
        fprintf(stderr, "Non-finite component in vector record %zu.\n", row + 1);
        return false;
    }
#if VDB_NATIVE_FLOAT_ORDER
    if (vector) memcpy(vector, encoded, store->data.dimensions * sizeof(*vector));
#endif
    return true;
}

static bool load_rows(VdbStore *store, size_t count, VdbLogHash *fingerprint,
                      bool provisional)
{
    if (count == 0) {
        return true;
    }
    if (!store->metadata_only && !(store->writable ? reserve_ids(store, count) : reserve_rows(store, count))) {
        return false;
    }
    unsigned char block[LOG_READ_BUFFER];
    size_t frame_bytes = frame_size(store);
    size_t frames_per_block = sizeof(block) / frame_bytes;
    int64_t offset = store->end;

    for (size_t row = store->data.count; row < count;) {
        size_t remaining = count - row;
        size_t frames = remaining < frames_per_block ? remaining : frames_per_block;
        size_t bytes = frames * frame_bytes;
        if (!vdb_file_read_at(store->fd, block, bytes, offset)) {
            return sys_error("Read vector frames");
        }
        if (fingerprint != NULL) {
            vdb_log_hash_update(fingerprint, block, bytes);
        }
        for (size_t i = 0; i < frames; ++i) {
            const unsigned char *frame = block + i * frame_bytes;
            if (provisional) {
                /* Reconstruct insertion order from the same bytes we hash.
                 * Nothing may consume these rows until the old snapshot's
                 * full prefix fingerprint matches. */
                store->data.ids[row + i] = vdb_unpack_le(frame, 8);
                store->data.tags[row + i] = (uint32_t)vdb_unpack_le(frame + 8, 4);
                size_t width = store->data.dimensions;
                memcpy(store->data.vectors + (row + i) * width, frame + 12, width * sizeof(float));
            } else if (!decode_frame(store, frame, frame_bytes, row + i)) {
                return false;
            }
        }
        row += frames;
        offset += (int64_t)bytes;
    }
    store->data.count = count;
    store->end = offset;
    return true;
}

static bool verify_growth(const VdbStore *previous, VdbStore *store, VdbLogHash *hash);

static bool read_database(VdbStore *store, bool fingerprint, VdbGrowth *growth)
{
    const VdbStore *previous = growth ? growth->previous : NULL;
    int64_t length;
    bool regular;
    if (!vdb_file_info(store->fd, &length, &regular)) {
        return sys_error("Inspect database");
    }
    if (!regular || length < HEADER_SIZE) {
        fputs("Expected a vector database file with a complete header.\n", stderr);
        return false;
    }
    unsigned char header[HEADER_SIZE];
    if (!vdb_file_read_at(store->fd, header, sizeof(header), 0)) {
        return sys_error("Read database header");
    }
    uint64_t dimensions = vdb_unpack_le(header + 8, 4);
    if (memcmp(header, MAGIC, sizeof(MAGIC)) != 0 ||
        vdb_unpack_le(header + 12, 4) != checksum(&store->crc32, header, 12) ||
        dimensions == 0 || dimensions > VDB_MAX_DIMENSIONS) {
        fputs("Invalid vector database header.\n", stderr);
        return false;
    }
    store->data.dimensions = (size_t)dimensions;
    uintmax_t payload = (uintmax_t)(length - HEADER_SIZE);
    uintmax_t count = payload / frame_size(store);
    if (count > SIZE_MAX) {
        fputs("Database has too many records.\n", stderr);
        return false;
    }
    store->end = HEADER_SIZE;
    store->incomplete_tail = payload % frame_size(store) != 0;
    if (VDB_CHECK_WRITER_HASH && store->writable) fingerprint = true;
    VdbLogHash hash = vdb_log_hash_start();
    if (fingerprint) {
        vdb_log_hash_update(&hash, header, sizeof(header));
    }
    /* Capture the canonical cache boundary during the same locked decode.
     * A stale cache must match these bytes, even after file replacement. */
    if (fingerprint && store->prefix_rows && store->prefix_rows < count) {
        bool reuse = VDB_NATIVE_FLOAT_ORDER && previous &&
                     previous->data.dimensions == store->data.dimensions &&
                     previous->data.count == store->prefix_rows;
        if (reuse && count <= UINT32_MAX && count - store->prefix_rows <= growth->limit) {
            /* Reserve the tail only after checking every old byte under lock. */
            if (verify_growth(previous, store, &hash)) {
                if (!reserve_growth(store, previous, (size_t)count, growth->limit)) return false;
                store->data.count = store->prefix_rows;
                store->end = previous->end;
                growth->inherited = true;
            }
        } else if (!reserve_rows(store, (size_t)count) ||
                   !load_rows(store, store->prefix_rows, &hash, reuse)) return false;
        store->prefix_fingerprint = vdb_log_hash_value(&hash);
        if (reuse && (!store->data.count || store->prefix_fingerprint != previous->fingerprint)) {
            /* Replacement or in-place change. Validate every frame again
             * under this same lock, including CRC and finite components. */
            store->data.count = 0;
            store->end = HEADER_SIZE;
            store->prefix_rows = 0;
            hash = vdb_log_hash_start();
            vdb_log_hash_update(&hash, header, sizeof(header));
        }
    } else {
        store->prefix_rows = 0;
    }
    if (!load_rows(store, (size_t)count, fingerprint ? &hash : NULL, false)) {
        return false;
    }
    if (fingerprint) {
        store->fingerprint = vdb_log_hash_value(&hash);
        if (store->writable) store->writer_hash = hash;
    }
    return true;
}

static VdbStore *open_store(const char *path, bool writable, bool fingerprint, VdbGrowth *growth)
{
    VdbFile fd = vdb_file_open(path, writable);
    if (fd == VDB_FILE_INVALID) {
        sys_error("Open vector database");
        return NULL;
    }
    if (!vdb_file_lock(fd, writable)) {
        sys_error("Lock vector database");
        vdb_file_close(fd);
        return NULL;
    }
    VdbStore *store = calloc(1, sizeof(*store));
    if (store == NULL) {
        sys_error("Allocate store");
        vdb_file_close(fd);
        return NULL;
    }
    store->fd = fd;
    store->writable = writable;
    store->prefix_rows = growth ? growth->previous->data.count : 0;
    crc32_init(&store->crc32);
    if (!read_database(store, fingerprint, growth)) {
        vdb_store_close(store);
        return NULL;
    }
    return store;
}

static bool verify_log(const VdbStore *snapshot, VdbFile file, uint64_t *legacy,
                       int64_t prefix_end, uint64_t prefix_hash);

static bool writer_contents_match(const VdbStore *cached, VdbFile fd)
{
#ifdef _WIN32
    if (cached->usn && cached->usn == vdb_file_usn(fd, false)) return true;
#endif
    return !VDB_CHECK_WRITER_HASH || verify_log(cached, fd, NULL, 0, 0);
}

/* Another writer may have appended while our descriptor was closed. Trust
 * the ID table only after hashing the entire committed prefix under lock.
 * Any failure discards this candidate, including partially replayed IDs. */
static bool resume_tail(VdbStore *store, VdbFile fd, uint64_t length)
{
    if (!store->writer_hash.size || length <= (uint64_t)store->end || length > INT64_MAX)
        return false;
    uint64_t bytes = length - (uint64_t)store->end;
    uint64_t rows = bytes / frame_size(store);
    if (!rows || rows > SIZE_MAX - store->data.count ||
        !verify_log(store, fd, NULL, 0, 0)) return false;
    store->fd = fd;
    if (!load_rows(store, store->data.count + (size_t)rows, &store->writer_hash, false)) {
        store->fd = VDB_FILE_INVALID;
        return false;
    }
    store->incomplete_tail = bytes % frame_size(store) != 0;
    store->fingerprint = vdb_log_hash_value(&store->writer_hash);
    return true;
}

/* Never hold a POSIX record lock or a descriptor between SDK calls.
 * A replacement or changed prefix invalidates the ID set. */
VdbStore *vdb_store_resume(VdbStore *cached, const char *path)
{
    if (cached) {
        VdbFile fd = vdb_file_open(path, true);
        if (fd != VDB_FILE_INVALID) {
            VdbFileStamp current;
            const VdbFileStamp *last = &cached->stamp;
            if (vdb_file_lock(fd, true) && vdb_file_stamp(fd, &current) &&
                current.device == last->device && current.file == last->file &&
                ((current.size == last->size && current.modified == last->modified &&
                  current.changed == last->changed && writer_contents_match(cached, fd)) ||
                 (current.size > last->size && resume_tail(cached, fd, current.size)))) {
                cached->fd = fd;
                return cached;
            }
            vdb_file_close(fd);
        }
        vdb_store_close(cached);
        /* On POSIX the first external change triggers a fully validated
         * reload. Start tracking prefix hashes from there so a single
         * uncontended writer never pays for an extra hash pass. */
        return open_store(path, true, true, NULL);
    }
    return open_store(path, true, false, NULL);
}

VdbStore *vdb_store_pause(VdbStore *store)
{
#ifdef _WIN32
    if (!store->failed) store->usn = vdb_file_usn(store->fd, true);
#endif
    if (!store->failed && vdb_file_stamp(store->fd, &store->stamp)) {
        bool closed = vdb_file_close(store->fd);
        store->fd = VDB_FILE_INVALID;
        if (closed) return store;
    }
    vdb_store_close(store);
    return NULL;
}

VdbStore *vdb_store_open(const char *path, bool writable)
{
    return open_store(path, writable, false, NULL);
}

VdbStore *vdb_store_snapshot(const char *path, bool fingerprint)
{
    return vdb_store_snapshot_split(path, fingerprint, NULL);
}

VdbStore *vdb_store_snapshot_split(const char *path, bool fingerprint, VdbGrowth *growth)
{
    if (growth) growth->inherited = false;
    VdbStore *store = open_store(path, false, fingerprint, growth);
    if (store == NULL) {
        return NULL;
    }
    (void)vdb_file_stamp(store->fd, &store->stamp);
    bool closed = vdb_file_close(store->fd);
    store->fd = VDB_FILE_INVALID;
    if (!closed) {
        sys_error("Close snapshot file");
        vdb_store_close(store);
        return NULL;
    }
    return store;
}

const VdbData *vdb_store_data(const VdbStore *store)
{
    return &store->data;
}

uint64_t vdb_store_fingerprint(const VdbStore *store)
{
    return store->fingerprint;
}

static bool snapshot_length_matches(const VdbStore *snapshot, VdbFile file)
{
    int64_t length;
    bool regular;
    return vdb_file_info(file, &length, &regular) && regular && length >= snapshot->end &&
           (uint64_t)(length - snapshot->end) < frame_size(snapshot);
}

typedef struct {
    VdbFile fd;
    VdbLogHash hash;
    uint64_t end;
    uint64_t *legacy;
} LogRange;

static bool read_range(void *arg)
{
    LogRange *r = arg;
    unsigned char bytes[256 * 1024];
    while (r->hash.size < r->end) {
        uint64_t remaining = r->end - r->hash.size;
        size_t count = remaining < sizeof(bytes) ? (size_t)remaining : sizeof(bytes);
        if (!vdb_file_read_at(r->fd, bytes, count, (int64_t)r->hash.size)) return false;
        vdb_log_hash_update(&r->hash, bytes, count);
        if (r->legacy) *r->legacy = vdb_digest(*r->legacy, bytes, count);
    }
    return true;
}

static bool verify_log(const VdbStore *snapshot, VdbFile file, uint64_t *legacy,
                       int64_t prefix_end, uint64_t prefix_hash)
{
    LogRange r = {.fd = file, .hash = vdb_log_hash_start(), .legacy = legacy};
    if (legacy) *legacy = VDB_FNV_OFFSET;
    if (prefix_end) {
        r.end = (uint64_t)prefix_end;
        if (!read_range(&r) || vdb_log_hash_value(&r.hash) != prefix_hash) return false;
    }
    r.end = (uint64_t)snapshot->end;
    return read_range(&r) && vdb_log_hash_value(&r.hash) == snapshot->fingerprint;
}

/* Keep the hash state at a complete stripe near the midpoint. POSIX pread
 * lets both ranges use the locked descriptor without a shared seek offset.
 * The suffix is speculative until every lane at the split matches. The two
 * checks together reproduce the serial fingerprint, including its tail. */
static bool verify_growth(const VdbStore *previous, VdbStore *store, VdbLogHash *hash)
{
    uint64_t end = (uint64_t)previous->end;
    LogRange first = {.fd = store->fd, .hash = vdb_log_hash_start(), .end = end};
#ifndef _WIN32
    if (previous->midpoint.size) {
        first.end = previous->midpoint.size;
        LogRange second = {.fd = store->fd, .hash = previous->midpoint, .end = end};
        if (!vdb_run_parallel(read_range, &first, read_range, &second) ||
            memcmp(first.hash.lanes, previous->midpoint.lanes, sizeof(first.hash.lanes)) ||
            vdb_log_hash_value(&second.hash) != previous->fingerprint) return false;
        store->midpoint = first.hash;
        *hash = second.hash;
        return true;
    }
    /* Seed a split during the first verification, including layout open.
     * Small databases stay serial to avoid paying for a helper thread. */
    if (end >= 16 * 1024 * 1024) {
        first.end = end / (2 * VDB_LOG_HASH_STRIPE) * VDB_LOG_HASH_STRIPE;
        if (!read_range(&first)) return false;
        store->midpoint = first.hash;
        first.end = end;
    }
#endif
    if (!read_range(&first) || vdb_log_hash_value(&first.hash) != previous->fingerprint) {
        store->midpoint = (VdbLogHash){0};
        return false;
    }
    *hash = first.hash;
    return true;
}

/* The database read lock covers both identity and content checks. Windows
 * timestamps alone cannot distinguish rapid rewrites of the same size. */
static bool same_generation(const VdbStore *store, VdbFile fd)
{
    VdbFileStamp now;
    const VdbFileStamp *old = &store->stamp;
    return old->size >= HEADER_SIZE && vdb_file_stamp(fd, &now) &&
           now.device == old->device && now.file == old->file && now.size == old->size &&
           now.modified == old->modified && now.changed == old->changed &&
           (!VDB_CHECK_WRITER_HASH || verify_log(store, fd, NULL, 0, 0));
}

bool vdb_store_current(const VdbStore *store, const char *path)
{
    VdbFile fd = vdb_file_open(path, false);
    if (fd == VDB_FILE_INVALID) return false;
    bool ok = vdb_file_lock(fd, false) && same_generation(store, fd);
    return vdb_file_close(fd) && ok;
}

/* Validate every complete frame on a miss without allocating vector, ID
 * or tag arrays. A partial trailing frame is ignored exactly as on open. */
bool vdb_store_inspect(const char *path, VdbMetadata *metadata)
{
    VdbFile fd = vdb_file_open(path, false);
    if (fd == VDB_FILE_INVALID) return false;
    bool ok = vdb_file_lock(fd, false);
    VdbStore probe = {.fd = fd, .stamp = metadata->stamp, .fingerprint = metadata->fingerprint,
                      .metadata_only = true};
    probe.data.dimensions = metadata->dimensions;
    probe.end = HEADER_SIZE + (int64_t)(metadata->records * frame_size(&probe));
    if (ok && !same_generation(&probe, fd)) {
        crc32_init(&probe.crc32);
        ok = read_database(&probe, VDB_CHECK_WRITER_HASH, NULL);
        if (ok) {
            *metadata = (VdbMetadata){.dimensions = probe.data.dimensions,
                                      .records = probe.data.count, .fingerprint = probe.fingerprint};
            (void)vdb_file_stamp(fd, &metadata->stamp);
        }
    }
    return vdb_file_close(fd) && ok;
}

static bool snapshot_is_current(const VdbStore *snapshot, VdbFile file, uint64_t *legacy)
{
    return snapshot_length_matches(snapshot, file) && verify_log(snapshot, file, legacy, 0, 0);
}

VdbStore *vdb_store_prepare_layout(const char *path, size_t dimensions, size_t count,
                                   uint64_t fingerprint, VdbData **data)
{
    if (dimensions == 0 || dimensions > VDB_MAX_DIMENSIONS ||
        count > (uint64_t)(INT64_MAX - HEADER_SIZE) / (FRAME_OVERHEAD + 4 * dimensions)) {
        return NULL;
    }
    VdbStore *snapshot = calloc(1, sizeof(*snapshot));
    if (snapshot == NULL) {
        return NULL;
    }
    snapshot->data.dimensions = dimensions;
    snapshot->data.count = count;
    snapshot->fingerprint = fingerprint;
    snapshot->end = HEADER_SIZE + (int64_t)count * (int64_t)frame_size(snapshot);
    snapshot->fd = vdb_file_open(path, false);
    if (snapshot->fd == VDB_FILE_INVALID || !vdb_file_lock(snapshot->fd, false) ||
        !snapshot_length_matches(snapshot, snapshot->fd)) {
        vdb_store_close(snapshot);
        return NULL;
    }
    *data = &snapshot->data;
    return snapshot;
}

bool vdb_store_allocate_layout(VdbStore *snapshot)
{
    return reserve_rows(snapshot, snapshot->data.count);
}

VdbData *vdb_store_adopt_layout_map(VdbStore *snapshot, void *address, size_t length, uint64_t *ids)
{
    if (ids) {
        free(snapshot->data.ids);
        snapshot->data.ids = ids;
        snapshot->mapped_ids = true;
    }
    snapshot->layout_map = address;
    snapshot->layout_length = length;
    free(snapshot->vector_buffer);
    snapshot->vector_buffer = NULL;
    free(snapshot->data.tags);
    return &snapshot->data;
}

bool vdb_store_layout_is_mapped(const VdbStore *snapshot)
{
    return snapshot->layout_map != NULL;
}

bool vdb_store_validate_layout(VdbStore *snapshot)
{
    VdbLogHash hash;
    bool current = verify_growth(snapshot, snapshot, &hash);
    if (current) (void)vdb_file_stamp(snapshot->fd, &snapshot->stamp);
    bool closed = vdb_file_close(snapshot->fd);
    snapshot->fd = VDB_FILE_INVALID;
    return current && closed;
}

/* Bind the cached prefix and full snapshot to the same locked read.
 * Even a same-length replacement cannot seed a different graph. */
bool vdb_store_matches_prefix(const VdbStore *snapshot, const char *path, size_t rows,
                              uint64_t fingerprint)
{
    if (!rows || rows >= snapshot->data.count) return false;
    if (snapshot->prefix_rows == rows) return snapshot->prefix_fingerprint == fingerprint;
    int64_t end = HEADER_SIZE + (int64_t)rows * (int64_t)frame_size(snapshot);
    VdbFile file = vdb_file_open(path, false);
    if (file == VDB_FILE_INVALID) return false;
    bool matches = vdb_file_lock(file, false) && snapshot_length_matches(snapshot, file) &&
                   verify_log(snapshot, file, NULL, end, fingerprint);
    vdb_file_close(file);
    return matches;
}

bool vdb_store_matches_legacy(const VdbStore *snapshot, const char *path, uint64_t fingerprint)
{
    VdbFile file = vdb_file_open(path, false);
    if (file == VDB_FILE_INVALID) {
        return false;
    }
    uint64_t legacy = 0;
    bool matches = vdb_file_lock(file, false) && snapshot_is_current(snapshot, file, &legacy) &&
                   legacy == fingerprint;
    vdb_file_close(file);
    return matches;
}

bool vdb_store_publish_cache(const VdbStore *snapshot, const char *path,
                             const char *temporary, const char *cache_path)
{
    VdbFile file = vdb_file_open(path, false);
    if (file == VDB_FILE_INVALID) {
        return false;
    }
    bool ok = vdb_file_lock(file, false) && snapshot_is_current(snapshot, file, NULL) &&
              vdb_file_replace(temporary, cache_path);
    vdb_file_close(file);
    return ok;
}

/* Encode and check the entire group before touching the log. The file lock
 * covers all frames and the sync. A failed I/O invalidates the cached set. */
bool vdb_store_add_batch(VdbStore *store, const uint64_t *ids, const uint32_t *tags,
                         const float *vectors, size_t count)
{
    if (!store->writable || store->failed || !count || !ids || !vectors) return false;
    size_t row = store->data.count;
    size_t size = frame_size(store);
    if (count > SIZE_MAX - row || count > SIZE_MAX / size ||
        count > (uintmax_t)(INT64_MAX - store->end) / size ||
        !reserve_ids(store, row + count)) return false;

    unsigned char single[FRAME_OVERHEAD + 4 * VDB_MAX_DIMENSIONS];
    size_t bytes = size * count;
    unsigned char *frames = bytes <= sizeof(single) ? single : malloc(bytes);
    if (!frames) return false;
    bool ok = false;
    /* Staged IDs are private until sync. Undo in reverse probe order on
     * validation failure, so collisions cannot break an existing chain. */
    size_t staged = 0;
    for (; staged < count; ++staged) {
        uint64_t id = ids[staged];
        size_t slot = id ? id_slot(store->slots, store->slot_count, id) : 0;
        if (id ? store->slots[slot] != 0 : store->has_zero) {
            fputs("Vector ID already exists.\n", stderr);
            goto done;
        }
        unsigned char *frame = frames + staged * size;
        vdb_pack_le(frame, 8, id);
        vdb_pack_le(frame + 8, 4, tags ? tags[staged] : 0);
        const float *vector = vectors + staged * store->data.dimensions;
        /* Validate the bytes staged for the CRC, even when the caller
         * supplied a buffer that could change after SDK validation. */
        uint32_t invalid = 0;
#if VDB_NATIVE_FLOAT_ORDER
        memcpy(frame + 12, vector, store->data.dimensions * sizeof(float));
#endif
        for (size_t axis = 0; axis < store->data.dimensions; ++axis) {
            uint32_t bits;
#if VDB_NATIVE_FLOAT_ORDER
            memcpy(&bits, frame + 12 + axis * 4, sizeof(bits));
#else
            memcpy(&bits, vector + axis, sizeof(bits));
            vdb_pack_le(frame + 12 + axis * 4, 4, bits);
#endif
            invalid |= (bits & UINT32_C(0x7f800000)) == UINT32_C(0x7f800000);
        }
        if (invalid) goto done;
        vdb_pack_le(frame + size - 4, 4, checksum(&store->crc32, frame, size - 4));
        if (id) store->slots[slot] = id;
        else store->has_zero = true;
    }
    if ((store->incomplete_tail && !vdb_file_truncate(store->fd, store->end)) ||
        !vdb_file_write_at(store->fd, frames, bytes, store->end) ||
        !vdb_file_sync(store->fd)) {
        store->failed = true;
        sys_error("Append vector records");
        goto done;
    }
    if (store->writer_hash.size) {
        vdb_log_hash_update(&store->writer_hash, frames, bytes);
        store->fingerprint = vdb_log_hash_value(&store->writer_hash);
    }
    store->data.count += count;
    store->end += (int64_t)bytes;
    store->incomplete_tail = false;
    ok = true;
done:
    while (!ok && staged) {
        uint64_t id = ids[--staged];
        if (id) store->slots[id_slot(store->slots, store->slot_count, id)] = 0;
        else store->has_zero = false;
    }
    if (frames != single) free(frames);
    return ok;
}

bool vdb_store_add(VdbStore *store, uint64_t id, uint32_t tag, const float *vector)
{
    return vdb_store_add_batch(store, &id, &tag, vector, 1);
}

void vdb_store_close(VdbStore *store)
{
    if (store == NULL) {
        return;
    }
    if (store->fd != VDB_FILE_INVALID) {
        vdb_file_close(store->fd);
    }
    free(store->slots);
    if (store->rows) {
        lock_rows();
        bool last = --store->rows->references == 0;
        unlock_rows();
        if (!last) {
            free(store);
            return;
        }
        free(store->rows);
    }
    if (!store->mapped_ids) free(store->data.ids);
    if (store->layout_map != NULL) {
        vdb_file_unmap(store->layout_map, store->layout_length);
    } else {
        free(store->data.tags);
        free(store->vector_buffer);
    }
    free(store);
}
