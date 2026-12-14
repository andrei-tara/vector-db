#ifndef VDB_EMBED_H
#define VDB_EMBED_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum { VDB_TEXT_DIMENSIONS = 256, VDB_TEXT_MAX_TOKENS = 254 };

typedef struct VdbEmbedding VdbEmbedding;

typedef enum {
    VDB_EMBED_OK,
    VDB_EMBED_INVALID_UTF8,
    VDB_EMBED_EMPTY,
    VDB_EMBED_TOO_LONG,
    VDB_EMBED_INVALID_NORM,
    VDB_EMBED_SINK_FAILED,
    VDB_EMBED_NO_MEMORY,
} VdbEmbedStatus;

/* Byte offsets refer to the original UTF-8 text. The vector is borrowed for
 * the duration of the callback. */
typedef bool (*VdbChunkSink)(void *context, size_t begin, size_t end, const float *vector);

/* Accepts an asset directory, a packed model file, or --builtin. */
VdbEmbedding *vdb_embedding_open(const char *path);
bool vdb_embedding_pack(const char *source, const char *destination);
void vdb_embedding_close(VdbEmbedding *embedding);
uint64_t vdb_embedding_fingerprint(const VdbEmbedding *embedding);
VdbEmbedStatus vdb_embed_text(const VdbEmbedding *embedding, const char *text, float *out);
VdbEmbedStatus vdb_embed_chunks(const VdbEmbedding *embedding, const char *text,
                               size_t limit, VdbChunkSink sink, void *context);
const char *vdb_embed_error(VdbEmbedStatus status);

#endif
