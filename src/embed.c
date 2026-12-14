#include "embed.h"
#include "encoding.h"
#include "log_hash.h"
#include "platform.h"

#include <float.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    VOCAB_ROWS = 30522, SOURCE_WIDTH = 1024, WEIGHT_BLOCK_ROWS = 64,
    VOCAB_SLOT_COUNT = 65536, TOKEN_BYTES = 128, MAX_WORD_SCALARS = 100,
    UNK_ID = 100, CLS_ID = 101, SEP_ID = 102,
};

_Static_assert(sizeof(float) == 4 && FLT_RADIX == 2 && FLT_MANT_DIG == 24 &&
               FLT_MAX_EXP == 128, "The embedding model requires IEEE 754 binary32.");

typedef struct {
    uint32_t hash;
    uint16_t row_plus_one;
} Slot;

typedef struct {
    size_t length;
    char text[TOKEN_BYTES];
} Token;

struct VdbEmbedding {
    float *weights;
    Token vocabulary[VOCAB_ROWS];
    Slot slots[VOCAB_SLOT_COUNT];
};

typedef struct {
    uint16_t id;
    const char *begin;
    const char *end;
} Piece;

static uint32_t token_hash(const char *text, size_t length, bool continued)
{
    uint32_t hash = UINT32_C(2166136261);
    if (continued) {
        hash = (hash ^ '#') * UINT32_C(16777619);
        hash = (hash ^ '#') * UINT32_C(16777619);
    }
    for (size_t i = 0; i < length; ++i) {
        hash = (hash ^ (unsigned char)text[i]) * UINT32_C(16777619);
    }
    return hash;
}

static size_t next_slot(size_t slot)
{
    return (slot + 1) & (VOCAB_SLOT_COUNT - 1);
}

static size_t first_slot(uint32_t hash)
{
    return (hash ^ (hash >> 16)) & (VOCAB_SLOT_COUNT - 1);
}

static int find_token(const VdbEmbedding *model, const char *text, size_t length, bool continued)
{
    uint32_t hash = token_hash(text, length, continued);
    size_t prefix = continued ? 2 : 0;
    for (size_t slot = first_slot(hash); model->slots[slot].row_plus_one != 0; slot = next_slot(slot)) {
        if (model->slots[slot].hash != hash) {
            continue;
        }
        size_t row = model->slots[slot].row_plus_one - 1;
        const Token *token = &model->vocabulary[row];
        if (token->length == length + prefix &&
            (!continued || (token->text[0] == '#' && token->text[1] == '#')) &&
            memcmp(token->text + prefix, text, length) == 0) {
            return (int)row;
        }
    }
    return -1;
}

static FILE *open_asset(const char *directory, const char *name)
{
    size_t length = strlen(directory);
    size_t suffix = strlen(name) + 2;
    char *path = length <= SIZE_MAX - suffix ? malloc(length + suffix) : NULL;
    if (path == NULL) {
        fputs("Unable to allocate a model asset path.\n", stderr);
        return NULL;
    }
    memcpy(path, directory, length);
    path[length] = '/';
    memcpy(path + length + 1, name, suffix - 1);
    FILE *file = vdb_fopen(path, "rb");
    if (file == NULL) {
        perror(path);
    }
    free(path);
    return file;
}

static bool load_vocabulary(VdbEmbedding *model, FILE *file)
{
    for (size_t row = 0; row < VOCAB_ROWS; ++row) {
        Token *token = &model->vocabulary[row];
        if (fgets(token->text, TOKEN_BYTES, file) == NULL) {
            return false;
        }
        token->length = strcspn(token->text, "\r\n");
        if (token->length == 0 ||
            (strcmp(token->text + token->length, "\n") != 0 &&
             strcmp(token->text + token->length, "\r\n") != 0)) {
            return false;
        }
        uint32_t hash = token_hash(token->text, token->length, false);
        if (find_token(model, token->text, token->length, false) >= 0) {
            return false;
        }
        size_t slot = first_slot(hash);
        while (model->slots[slot].row_plus_one != 0) {
            slot = next_slot(slot);
        }
        model->slots[slot] = (Slot){.hash = hash, .row_plus_one = (uint16_t)(row + 1)};
    }
    return fgetc(file) == EOF && !ferror(file) &&
           find_token(model, "[UNK]", 5, false) == UNK_ID &&
           find_token(model, "[CLS]", 5, false) == CLS_ID &&
           find_token(model, "[SEP]", 5, false) == SEP_ID;
}

static bool load_weights(VdbEmbedding *model, FILE *file)
{
    /* This reader accepts the pinned static model's single-tensor layout. */
    static const char expected[] =
        "{\"embedding.weight\":{\"dtype\":\"F32\",\"shape\":[30522,1024],\"data_offsets\":[0,125018112]}}";
    unsigned char length[8], header[88];
    if (fread(length, 1, sizeof(length), file) != sizeof(length) ||
        vdb_unpack_le(length, sizeof(length)) != sizeof(header) ||
        fread(header, 1, sizeof(header), file) != sizeof(header) ||
        memcmp(header, expected, sizeof(expected) - 1) != 0) {
        return false;
    }
    for (size_t i = sizeof(expected) - 1; i < sizeof(header); ++i) {
        if (header[i] != ' ') {
            return false;
        }
    }

    enum { ROW_BYTES = SOURCE_WIDTH * 4 };
    model->weights = malloc((size_t)VOCAB_ROWS * VDB_TEXT_DIMENSIONS * sizeof(float));
    unsigned char *block = malloc(WEIGHT_BLOCK_ROWS * ROW_BYTES);
    if (model->weights == NULL || block == NULL) {
        free(block);
        return false;
    }
    bool ok = true;
    for (size_t row = 0; row < VOCAB_ROWS && ok;) {
        size_t count = VOCAB_ROWS - row < WEIGHT_BLOCK_ROWS ? VOCAB_ROWS - row : WEIGHT_BLOCK_ROWS;
        if (fread(block, ROW_BYTES, count, file) != count) {
            ok = false;
            break;
        }
        for (size_t i = 0; i < count; ++i) {
            float *target = model->weights + (row + i) * VDB_TEXT_DIMENSIONS;
            const unsigned char *source = block + i * ROW_BYTES;
            for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
                uint32_t bits = (uint32_t)vdb_unpack_le(source + axis * 4, 4);
                memcpy(&target[axis], &bits, sizeof(bits));
                if (!isfinite(target[axis])) {
                    ok = false;
                    break;
                }
            }
        }
        row += count;
    }
    free(block);
    return ok && fgetc(file) == EOF && !ferror(file);
}

void vdb_embedding_close(VdbEmbedding *embedding)
{
    if (embedding != NULL) {
        free(embedding->weights);
        free(embedding);
    }
}

uint64_t vdb_embedding_fingerprint(const VdbEmbedding *embedding)
{
    /* Bump the profile version if tokenization or pooling changes. */
    static const unsigned char profile[] = "vector-db/wordpiece-static-256/1";
    static const unsigned char newline[] = "\n";
    VdbLogHash hash = vdb_log_hash_start();
    vdb_log_hash_update(&hash, profile, sizeof(profile));
    for (size_t i = 0; i < VOCAB_ROWS; ++i) {
        const Token *token = &embedding->vocabulary[i];
        vdb_log_hash_update(&hash, (const unsigned char *)token->text, token->length);
        vdb_log_hash_update(&hash, newline, sizeof(newline) - 1);
    }
    if (vdb_native_little_endian()) {
        vdb_log_hash_update(&hash, (const unsigned char *)embedding->weights,
                            (size_t)VOCAB_ROWS * VDB_TEXT_DIMENSIONS * sizeof(float));
    } else {
        unsigned char encoded[VDB_TEXT_DIMENSIONS * 4];
        for (size_t row = 0; row < VOCAB_ROWS; ++row) {
            for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
                uint32_t bits;
                memcpy(&bits, &embedding->weights[row * VDB_TEXT_DIMENSIONS + axis], sizeof(bits));
                vdb_pack_le(encoded + axis * 4, 4, bits);
            }
            vdb_log_hash_update(&hash, encoded, sizeof(encoded));
        }
    }
    return vdb_log_hash_value(&hash);
}

VdbEmbedding *vdb_embedding_open(const char *directory)
{
    VdbEmbedding *model = calloc(1, sizeof(*model));
    if (model == NULL) {
        fputs("Unable to allocate the embedding model.\n", stderr);
        return NULL;
    }
    FILE *file = open_asset(directory, "vocab.txt");
    if (file != NULL) {
        bool ok = load_vocabulary(model, file);
        fclose(file);
        if (ok) {
            file = open_asset(directory, "model.safetensors");
            if (file != NULL) {
                ok = load_weights(model, file);
                fclose(file);
                if (ok) {
                    return model;
                }
                fputs("Invalid or incomplete static embedding weights.\n", stderr);
            }
        } else {
            fputs("Invalid or incomplete WordPiece vocabulary.\n", stderr);
        }
    }
    vdb_embedding_close(model);
    return NULL;
}

/* Return the UTF-8 byte length, or zero for a malformed scalar. */
static size_t read_scalar(const char *text, unsigned *scalar)
{
    unsigned first = (unsigned char)text[0];
    if (first < 0x80) {
        *scalar = first;
        return 1;
    }
    if (first < 0xc2 || first > 0xf4) {
        return 0;
    }
    size_t width = first < 0xe0 ? 2 : first < 0xf0 ? 3 : 4;
    unsigned value = first & (0x7fu >> width);
    for (size_t i = 1; i < width; ++i) {
        unsigned next = (unsigned char)text[i];
        if ((next & 0xc0) != 0x80) {
            return 0;
        }
        value = (value << 6) | (next & 0x3f);
    }
    if ((width == 3 && value < 0x800) || (width == 4 && value < 0x10000) ||
        (value >= 0xd800 && value <= 0xdfff) || value > 0x10ffff) {
        return 0;
    }
    *scalar = value;
    return width;
}

static bool separator(unsigned cp)
{
    return cp <= 0x20 || (cp >= 0x7f && cp <= 0xa0) || cp == 0x1680 ||
           (cp >= 0x2000 && cp <= 0x200d) || cp == 0x2028 || cp == 0x2029 ||
           cp == 0x202f || cp == 0x205f || cp == 0x3000 || cp == 0xfeff;
}

static bool isolated(unsigned cp)
{
    return (cp >= '!' && cp <= '/') || (cp >= ':' && cp <= '@') ||
           (cp >= '[' && cp <= '`') || (cp >= '{' && cp <= '~') ||
           (cp >= 0x2010 && cp <= 0x2027) || (cp >= 0x2030 && cp <= 0x205e) ||
           (cp >= 0x3001 && cp <= 0x303f);
}

/* Greedy WordPiece over a basic token. Byte offsets are preserved by ASCII
 * folding. Search only at Unicode scalar boundaries. */
static int next_pieces(const VdbEmbedding *model, const char **cursor, Piece *pieces)
{
    const char *begin = *cursor;
    const char *end = begin;
    unsigned cp;
    size_t width;
    do {
        if (*begin == '\0') {
            return 0;
        }
        width = read_scalar(begin, &cp);
        if (width == 0) {
            return -1;
        }
        end = begin + width;
        if (!separator(cp)) {
            break;
        }
        begin = end;
    } while (true);

    size_t scalars = 1;
    if (!isolated(cp)) {
        while (*end != '\0') {
            width = read_scalar(end, &cp);
            if (width == 0) {
                return -1;
            }
            if (separator(cp) || isolated(cp)) {
                break;
            }
            end += width;
            ++scalars;
        }
    }
    *cursor = end;
    if (scalars <= MAX_WORD_SCALARS) {
        char word[MAX_WORD_SCALARS * 4];
        size_t length = (size_t)(end - begin);
        for (size_t i = 0; i < length; ++i) {
            char byte = begin[i];
            word[i] = byte >= 'A' && byte <= 'Z' ? (char)(byte + ('a' - 'A')) : byte;
        }
        int count = 0;
        for (size_t offset = 0; offset < length;) {
            size_t stop = length;
            int id;
            for (;;) {
                id = find_token(model, word + offset, stop - offset, offset != 0);
                if (id >= 0) {
                    break;
                }
                do {
                    --stop;
                } while (stop > offset && ((unsigned char)word[stop] & 0xc0) == 0x80);
                if (stop == offset) {
                    pieces[0] = (Piece){.id = UNK_ID, .begin = begin, .end = end};
                    return 1;
                }
            }
            pieces[count++] = (Piece){.id = (uint16_t)id, .begin = begin + offset, .end = begin + stop};
            offset = stop;
        }
        return count;
    }
    pieces[0] = (Piece){.id = UNK_ID, .begin = begin, .end = end};
    return 1;
}

static bool pool(const VdbEmbedding *model, const uint16_t *tokens, size_t count, float *out)
{
    memset(out, 0, VDB_TEXT_DIMENSIONS * sizeof(*out));
    for (size_t i = 0; i < count; ++i) {
        const float *row = model->weights + (size_t)tokens[i] * VDB_TEXT_DIMENSIONS;
        for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
            out[axis] += row[axis];
        }
    }
    double norm = 0.0;
    for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
        norm += (double)out[axis] * out[axis];
    }
    if (!(norm > 0.0) || !isfinite(norm)) {
        return false;
    }
    float scale = (float)(1.0 / sqrt(norm));
    if (!isfinite(scale)) {
        return false;
    }
    for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
        out[axis] *= scale;
    }
    return true;
}

VdbEmbedStatus vdb_embed_text(const VdbEmbedding *model, const char *text, float *out)
{
    uint16_t tokens[VDB_TEXT_MAX_TOKENS];
    size_t count = 0;
    Piece pieces[MAX_WORD_SCALARS];
    int n;
    while ((n = next_pieces(model, &text, pieces)) > 0) {
        if ((size_t)n > VDB_TEXT_MAX_TOKENS - count) {
            return VDB_EMBED_TOO_LONG;
        }
        for (int i = 0; i < n; ++i) {
            tokens[count++] = pieces[i].id;
        }
    }
    if (n < 0) {
        return VDB_EMBED_INVALID_UTF8;
    }
    if (count == 0) {
        return VDB_EMBED_EMPTY;
    }
    return pool(model, tokens, count, out) ? VDB_EMBED_OK : VDB_EMBED_INVALID_NORM;
}

static VdbEmbedStatus send_chunk(const VdbEmbedding *model, const uint16_t *tokens, size_t count,
                                 size_t begin, size_t end, VdbChunkSink sink, void *context)
{
    float vector[VDB_TEXT_DIMENSIONS];
    if (!pool(model, tokens, count, vector)) {
        return VDB_EMBED_INVALID_NORM;
    }
    return sink(context, begin, end, vector) ? VDB_EMBED_OK : VDB_EMBED_SINK_FAILED;
}

VdbEmbedStatus vdb_embed_chunks(const VdbEmbedding *model, const char *text,
                               size_t limit, VdbChunkSink sink, void *context)
{
    if (limit == 0 || limit > VDB_TEXT_MAX_TOKENS) {
        return VDB_EMBED_TOO_LONG;
    }
    const char *cursor = text;
    uint16_t tokens[VDB_TEXT_MAX_TOKENS];
    size_t count = 0, begin = 0, end = 0;
    Piece pieces[MAX_WORD_SCALARS];
    int n;
    while ((n = next_pieces(model, &cursor, pieces)) > 0) {
        /* Keep the basic word intact when it can fit in a fresh chunk. */
        if (count > 0 && (size_t)n > limit - count) {
            VdbEmbedStatus status = send_chunk(model, tokens, count, begin, end, sink, context);
            if (status != VDB_EMBED_OK) {
                return status;
            }
            count = 0;
        }
        for (int i = 0; i < n; ++i) {
            if (count == 0) {
                begin = (size_t)(pieces[i].begin - text);
            }
            tokens[count++] = pieces[i].id;
            end = (size_t)(pieces[i].end - text);
            if (count == limit) {
                VdbEmbedStatus status = send_chunk(model, tokens, count, begin, end, sink, context);
                if (status != VDB_EMBED_OK) {
                    return status;
                }
                count = 0;
            }
        }
    }
    if (n < 0) {
        return VDB_EMBED_INVALID_UTF8;
    }
    return count == 0 ? VDB_EMBED_OK : send_chunk(model, tokens, count, begin, end, sink, context);
}

const char *vdb_embed_error(VdbEmbedStatus status)
{
    switch (status) {
        case VDB_EMBED_OK: return "OK";
        case VDB_EMBED_INVALID_UTF8: return "Invalid UTF-8";
        case VDB_EMBED_EMPTY: return "No tokens to embed";
        case VDB_EMBED_TOO_LONG: return "Text exceeds the 254 WordPiece token limit";
        case VDB_EMBED_INVALID_NORM: return "Embedding has an invalid norm";
        case VDB_EMBED_SINK_FAILED: return "Unable to index a passage";
    }
    return "Embedding failed";
}
