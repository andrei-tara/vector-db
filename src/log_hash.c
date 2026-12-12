#include "log_hash.h"
#include "encoding.h"

#include <string.h>

/* Seed-zero XXH64, following the xxHash specification.
 * https://github.com/Cyan4973/xxHash/blob/dev/doc/xxhash_spec.md#xxh64-algorithm-description */
#define PRIME_1 UINT64_C(0x9e3779b185ebca87)
#define PRIME_2 UINT64_C(0xc2b2ae3d27d4eb4f)
#define PRIME_3 UINT64_C(0x165667b19e3779f9)
#define PRIME_4 UINT64_C(0x85ebca77c2b2ae63)
#define PRIME_5 UINT64_C(0x27d4eb2f165667c5)

static uint64_t rotate_left(uint64_t value, unsigned bits)
{
    return (value << bits) | (value >> (64 - bits));
}

static uint64_t mix_lane(uint64_t accumulator, uint64_t lane)
{
    return rotate_left(accumulator + lane * PRIME_2, 31) * PRIME_1;
}

static void hash_stripe(VdbLogHash *hash, const unsigned char *stripe)
{
    for (size_t i = 0; i < 4; ++i) {
        hash->lanes[i] = mix_lane(hash->lanes[i], vdb_unpack_le(stripe + 8 * i, 8));
    }
}

VdbLogHash vdb_log_hash_start(void)
{
    uint64_t prime = PRIME_1;
    return (VdbLogHash){.lanes = {prime + PRIME_2, PRIME_2, 0, 0 - prime}};
}

void vdb_log_hash_update(VdbLogHash *hash, const unsigned char *bytes, size_t length)
{
    if (length == 0) {
        return;
    }
    size_t pending = (size_t)(hash->size % VDB_LOG_HASH_STRIPE);
    hash->size += length;
    if (pending != 0) {
        size_t fill = VDB_LOG_HASH_STRIPE - pending;
        if (length < fill) {
            memcpy(hash->tail + pending, bytes, length);
            return;
        }
        memcpy(hash->tail + pending, bytes, fill);
        hash_stripe(hash, hash->tail);
        bytes += fill;
        length -= fill;
    }
    while (length >= VDB_LOG_HASH_STRIPE) {
        hash_stripe(hash, bytes);
        bytes += VDB_LOG_HASH_STRIPE;
        length -= VDB_LOG_HASH_STRIPE;
    }
    if (length != 0) {
        memcpy(hash->tail, bytes, length);
    }
}

uint64_t vdb_log_hash_value(const VdbLogHash *hash)
{
    uint64_t digest = PRIME_5;
    if (hash->size >= VDB_LOG_HASH_STRIPE) {
        digest = rotate_left(hash->lanes[0], 1) + rotate_left(hash->lanes[1], 7) +
                 rotate_left(hash->lanes[2], 12) + rotate_left(hash->lanes[3], 18);
        for (size_t i = 0; i < 4; ++i) {
            digest ^= mix_lane(0, hash->lanes[i]);
            digest = digest * PRIME_1 + PRIME_4;
        }
    }
    digest += hash->size;

    const unsigned char *bytes = hash->tail;
    size_t remaining = (size_t)(hash->size % VDB_LOG_HASH_STRIPE);
    while (remaining >= 8) {
        digest ^= mix_lane(0, vdb_unpack_le(bytes, 8));
        digest = rotate_left(digest, 27) * PRIME_1 + PRIME_4;
        bytes += 8;
        remaining -= 8;
    }
    if (remaining >= 4) {
        digest ^= vdb_unpack_le(bytes, 4) * PRIME_1;
        digest = rotate_left(digest, 23) * PRIME_2 + PRIME_3;
        bytes += 4;
        remaining -= 4;
    }
    while (remaining != 0) {
        digest ^= *bytes++ * PRIME_5;
        digest = rotate_left(digest, 11) * PRIME_1;
        --remaining;
    }

    digest = (digest ^ (digest >> 33)) * PRIME_2;
    digest = (digest ^ (digest >> 29)) * PRIME_3;
    return digest ^ (digest >> 32);
}
