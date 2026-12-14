#ifndef VDB_ENCODING_H
#define VDB_ENCODING_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define VDB_FNV_OFFSET UINT64_C(14695981039346656037)

static inline bool vdb_native_little_endian(void)
{
    const uint16_t one = 1;
    return *(const unsigned char *)&one == 1;
}

static inline uint64_t vdb_unpack_le(const unsigned char *bytes, size_t length)
{
    uint64_t value = 0;
    for (size_t i = 0; i < length; ++i) {
        value |= (uint64_t)bytes[i] << (8 * i);
    }
    return value;
}

static inline void vdb_pack_le(unsigned char *bytes, size_t length, uint64_t value)
{
    for (size_t i = 0; i < length; ++i) {
        bytes[i] = (unsigned char)(value >> (8 * i));
    }
}

static inline uint64_t vdb_digest(uint64_t hash, const unsigned char *bytes, size_t length)
{
    for (size_t i = 0; i < length; ++i) {
        hash = (hash ^ bytes[i]) * UINT64_C(1099511628211);
    }
    return hash;
}

#endif
