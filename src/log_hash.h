#ifndef VDB_LOG_HASH_H
#define VDB_LOG_HASH_H

#include <stddef.h>
#include <stdint.h>

enum { VDB_LOG_HASH_STRIPE = 32 };

typedef struct {
    uint64_t lanes[4];
    uint64_t size;
    unsigned char tail[VDB_LOG_HASH_STRIPE];
} VdbLogHash;

VdbLogHash vdb_log_hash_start(void);
void vdb_log_hash_update(VdbLogHash *hash, const unsigned char *bytes, size_t length);
uint64_t vdb_log_hash_value(const VdbLogHash *hash);

#endif
