#include "embed.h"
#include "blink_text.h"
#include "encoding.h"
#include "log_hash.h"
#include "platform.h"
#include "store_file.h"
#include "text_utf8.h"

#include <errno.h>
#include <float.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(VDB_BUILTIN_BLINK_BYTES) && defined(_WIN32)
#include <windows.h>
#endif

enum {
    VOCAB_ROWS = 30522, SOURCE_WIDTH = 1024, WEIGHT_BLOCK_ROWS = 64,
    VOCAB_SLOT_COUNT = 65536, TOKEN_BYTES = 128, MAX_WORD_SCALARS = 100,
    UNK_ID = 100, CLS_ID = 101, SEP_ID = 102,
    PACKED_HEADER_BYTES = 40, PACKED_ROW_BYTES = VDB_TEXT_DIMENSIONS * 4,
    BLINK_HEADER_BYTES = 88, BLINK_VOCAB_BYTES = 718504, BLINK_CONFIG_BYTES = 200,
};

/* A little-endian header followed by LF-delimited tokens and packed FP32 rows. */
static const unsigned char MODEL_MAGIC[8] = {'V', 'D', 'B', 'M', 'O', 'D', 0, 1};
static const unsigned char BLINK_MAGIC[8] = {'V', 'D', 'B', 'M', 'O', 'D', 0, 2};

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
    uint64_t fingerprint;
    bool fingerprint_valid;
    bool blink;
    Token vocabulary[VOCAB_ROWS];
    Slot slots[VOCAB_SLOT_COUNT];
};

typedef struct {
    uint16_t id;
    const char *begin;
    const char *end;
} Piece;

typedef struct {
    VdbFile file;
    int64_t size;
    const unsigned char *bytes;
} ModelInput;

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

static size_t vocabulary_rows(const VdbEmbedding *model)
{
    return model->blink ? VDB_BLINK_ROWS : VOCAB_ROWS;
}

static char *asset_path(const char *directory, const char *name)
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
    return path;
}

static FILE *open_asset(const char *directory, const char *name)
{
    char *path = asset_path(directory, name);
    if (path == NULL) {
        return NULL;
    }
    FILE *file = vdb_fopen(path, "rb");
    if (file == NULL) {
        perror(path);
    }
    free(path);
    return file;
}

static bool insert_token(VdbEmbedding *model, size_t row)
{
    const Token *token = &model->vocabulary[row];
    uint32_t hash = token_hash(token->text, token->length, false);
    if (find_token(model, token->text, token->length, false) >= 0) {
        return false;
    }
    size_t slot = first_slot(hash);
    while (model->slots[slot].row_plus_one != 0) {
        slot = next_slot(slot);
    }
    model->slots[slot] = (Slot){.hash = hash, .row_plus_one = (uint16_t)(row + 1)};
    return true;
}

static bool valid_vocabulary(const VdbEmbedding *model)
{
    if (model->blink) {
        return find_token(model, "[UNK]", 5, false) == 0;
    }
    return find_token(model, "[UNK]", 5, false) == UNK_ID &&
           find_token(model, "[CLS]", 5, false) == CLS_ID &&
           find_token(model, "[SEP]", 5, false) == SEP_ID;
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
             strcmp(token->text + token->length, "\r\n") != 0) || !insert_token(model, row)) {
            return false;
        }
    }
    return fgetc(file) == EOF && !ferror(file) && valid_vocabulary(model);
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

static VdbLogHash embedding_hash_start(const VdbEmbedding *model)
{
    /* Bump the profile version if tokenization or pooling changes. */
    static const unsigned char profile[] = "vector-db/wordpiece-static-256/1";
    static const unsigned char blink_profile[] = "vector-db/blink-8m-fp32/1";
    VdbLogHash hash = vdb_log_hash_start();
    if (model->blink) {
        vdb_log_hash_update(&hash, blink_profile, sizeof(blink_profile));
    } else {
        vdb_log_hash_update(&hash, profile, sizeof(profile));
    }
    return hash;
}

static void pack_weight_row(unsigned char *bytes, const float *weights)
{
    for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
        uint32_t bits;
        memcpy(&bits, weights + axis, sizeof(bits));
        vdb_pack_le(bytes + axis * 4, 4, bits);
    }
}

static VdbLogHash hash_vocabulary(const VdbEmbedding *model)
{
    static const unsigned char newline[] = "\n";
    VdbLogHash hash = embedding_hash_start(model);
    for (size_t i = 0; i < vocabulary_rows(model); ++i) {
        const Token *token = &model->vocabulary[i];
        vdb_log_hash_update(&hash, (const unsigned char *)token->text, token->length);
        vdb_log_hash_update(&hash, newline, sizeof(newline) - 1);
    }
    return hash;
}

uint64_t vdb_embedding_fingerprint(const VdbEmbedding *embedding)
{
    if (embedding->fingerprint_valid) {
        return embedding->fingerprint;
    }
    VdbLogHash hash = hash_vocabulary(embedding);
    size_t rows = vocabulary_rows(embedding);
    if (vdb_native_little_endian()) {
        vdb_log_hash_update(&hash, (const unsigned char *)embedding->weights, rows * PACKED_ROW_BYTES);
    } else {
        unsigned char encoded[PACKED_ROW_BYTES];
        for (size_t row = 0; row < rows; ++row) {
            pack_weight_row(encoded, embedding->weights + row * VDB_TEXT_DIMENSIONS);
            vdb_log_hash_update(&hash, encoded, sizeof(encoded));
        }
    }
    return vdb_log_hash_value(&hash);
}

static bool load_packed_vocabulary(VdbEmbedding *model, const unsigned char *bytes, size_t length)
{
    const unsigned char *end = bytes + length;
    for (size_t row = 0; row < vocabulary_rows(model); ++row) {
        size_t remaining = (size_t)(end - bytes);
        const unsigned char *newline = memchr(bytes, '\n', remaining < TOKEN_BYTES ? remaining : TOKEN_BYTES);
        if (newline == NULL || newline == bytes) {
            return false;
        }
        size_t token_length = (size_t)(newline - bytes);
        if (token_length > TOKEN_BYTES - 2 || memchr(bytes, '\0', token_length) != NULL ||
            memchr(bytes, '\r', token_length) != NULL) {
            return false;
        }
        Token *token = &model->vocabulary[row];
        token->length = token_length;
        memcpy(token->text, bytes, token_length);
        if (!insert_token(model, row)) {
            return false;
        }
        bytes = newline + 1;
    }
    return bytes == end && valid_vocabulary(model);
}

static bool read_model_at(ModelInput input, unsigned char *bytes, size_t size, int64_t offset)
{
    if (input.bytes == NULL) {
        return vdb_file_read_at(input.file, bytes, size, offset);
    }
    if (offset < 0 || offset > input.size || size > (uint64_t)(input.size - offset)) {
        return false;
    }
    memcpy(bytes, input.bytes + (size_t)offset, size);
    return true;
}

static bool load_packed_weights(VdbEmbedding *model, ModelInput input, int64_t offset, VdbLogHash *hash)
{
    enum { BLOCK_ROWS = 512 };
    size_t rows = vocabulary_rows(model);
    model->weights = malloc(rows * PACKED_ROW_BYTES);
    if (model->weights == NULL) {
        return false;
    }
    bool little_endian = vdb_native_little_endian();
    for (size_t row = 0; row < rows;) {
        size_t count = rows - row < BLOCK_ROWS ? rows - row : BLOCK_ROWS;
        size_t length = count * PACKED_ROW_BYTES;
        float *weights = model->weights + row * VDB_TEXT_DIMENSIONS;
        unsigned char *bytes = (unsigned char *)weights;
        if (!read_model_at(input, bytes, length, offset)) {
            return false;
        }
        vdb_log_hash_update(hash, bytes, length);
        const uint32_t exponent = UINT32_C(0x7f800000);
        uint32_t nonfinite = 0;
        for (size_t i = 0; i < count * VDB_TEXT_DIMENSIONS; ++i) {
            uint32_t bits;
            if (little_endian) {
                memcpy(&bits, bytes + i * 4, sizeof(bits));
            } else {
                bits = (uint32_t)vdb_unpack_le(bytes + i * 4, 4);
                memcpy(weights + i, &bits, sizeof(bits));
            }
            nonfinite |= (bits & exponent) == exponent;
        }
        if (nonfinite != 0) {
            return false;
        }
        offset += (int64_t)length;
        row += count;
    }
    return true;
}

static bool load_packed_model(VdbEmbedding *model, ModelInput input)
{
    unsigned char header[PACKED_HEADER_BYTES];
    if (input.size < PACKED_HEADER_BYTES || !read_model_at(input, header, sizeof(header), 0) ||
        vdb_unpack_le(header + 16, 8) != VDB_TEXT_DIMENSIONS) {
        return false;
    }
    model->blink = memcmp(header, BLINK_MAGIC, sizeof(BLINK_MAGIC)) == 0;
    size_t rows = vocabulary_rows(model);
    if ((!model->blink && memcmp(header, MODEL_MAGIC, sizeof(MODEL_MAGIC)) != 0) ||
        vdb_unpack_le(header + 8, 8) != rows) {
        return false;
    }
    uint64_t vocabulary_bytes = vdb_unpack_le(header + 24, 8);
    if (vocabulary_bytes < rows * 2 || vocabulary_bytes > rows * (TOKEN_BYTES - 1) ||
        input.size != PACKED_HEADER_BYTES + (int64_t)vocabulary_bytes + (int64_t)(rows * PACKED_ROW_BYTES)) {
        return false;
    }
    size_t length = (size_t)vocabulary_bytes;
    unsigned char *vocabulary = malloc(length);
    VdbLogHash hash = embedding_hash_start(model);
    bool ok = vocabulary != NULL && read_model_at(input, vocabulary, length, PACKED_HEADER_BYTES) &&
              load_packed_vocabulary(model, vocabulary, length);
    if (ok) {
        vdb_log_hash_update(&hash, vocabulary, length);
    }
    free(vocabulary);
    if (!ok || !load_packed_weights(model, input, PACKED_HEADER_BYTES + (int64_t)length, &hash)) {
        return false;
    }
    model->fingerprint = vdb_log_hash_value(&hash);
    model->fingerprint_valid = model->fingerprint == vdb_unpack_le(header + 32, 8);
    return model->fingerprint_valid;
}

static bool read_blink_asset(const char *directory, const char *name, char *bytes, size_t length,
                             uint64_t expected)
{
    FILE *file = open_asset(directory, name);
    if (file == NULL) {
        return false;
    }
    bool ok = fread(bytes, 1, length, file) == length && fgetc(file) == EOF && !ferror(file);
    fclose(file);
    if (ok) {
        VdbLogHash hash = vdb_log_hash_start();
        vdb_log_hash_update(&hash, (const unsigned char *)bytes, length);
        ok = vdb_log_hash_value(&hash) == expected;
    }
    bytes[length] = '\0';
    return ok;
}

static const char *skip_json_space(const char *at)
{
    return at + strspn(at, " \t\r\n");
}

static bool load_blink_vocabulary(VdbEmbedding *model, const char *directory)
{
    static const char key[] = "\"vocab\": {";
    char *bytes = malloc(BLINK_VOCAB_BYTES + 1);
    if (bytes == NULL) {
        return false;
    }
    /* The pinned tokenizer fixes the vocabulary, WordPiece options, and BERT
     * normalization rules. Only its vocabulary needs to be decoded here. */
    bool ok = read_blink_asset(directory, "tokenizer.json", bytes, BLINK_VOCAB_BYTES,
                               UINT64_C(0x05528e728f75f6c7));
    const char *vocabulary = ok ? strstr(bytes, key) : NULL;
    if (vocabulary == NULL) {
        free(bytes);
        return false;
    }
    const char *cursor = vocabulary + sizeof(key) - 1;
    for (size_t row = 0; row < VDB_BLINK_ROWS; ++row) {
        const char *token_bytes = skip_json_space(cursor);
        if (*token_bytes++ != '"') {
            ok = false;
            break;
        }
        Token *token = &model->vocabulary[row];
        while (*token_bytes != '"' && *token_bytes != '\0' && token->length < TOKEN_BYTES - 2) {
            if (*token_bytes == '\\') {
                ++token_bytes;
                if (*token_bytes != '\\' && *token_bytes != '"') {
                    break;
                }
            }
            token->text[token->length++] = *token_bytes++;
        }
        if (*token_bytes != '"' || token->length == 0) {
            ok = false;
            break;
        }
        token_bytes = skip_json_space(token_bytes + 1);
        if (*token_bytes++ != ':') {
            ok = false;
            break;
        }
        char *end;
        unsigned long id = strtoul(token_bytes, &end, 10);
        if (end == token_bytes || id != row || !insert_token(model, row)) {
            ok = false;
            break;
        }
        cursor = skip_json_space(end);
        if (*cursor++ != (row + 1 == VDB_BLINK_ROWS ? '}' : ',')) {
            ok = false;
            break;
        }
    }
    free(bytes);
    return ok && valid_vocabulary(model);
}

static bool load_blink_model(VdbEmbedding *model, const char *directory)
{
    char config[BLINK_CONFIG_BYTES + 1];
    model->blink = true;
    if (!read_blink_asset(directory, "config.json", config, BLINK_CONFIG_BYTES,
                          UINT64_C(0x2c3ba8d1c9b7aa93)) || !load_blink_vocabulary(model, directory)) {
        return false;
    }
    char *path = asset_path(directory, "model.safetensors");
    if (path == NULL) {
        return false;
    }
    VdbFile file = vdb_file_open(path, false);
    free(path);
    if (file == VDB_FILE_INVALID) {
        return false;
    }

    static const char expected[] =
        "{\"embeddings\":{\"dtype\":\"F32\",\"shape\":[30000,256],\"data_offsets\":[0,30720000]}}  ";
    _Static_assert(sizeof(expected) - 1 == BLINK_HEADER_BYTES - 8, "Blink SafeTensors header size");
    unsigned char header[BLINK_HEADER_BYTES];
    int64_t size;
    bool regular;
    VdbLogHash hash = hash_vocabulary(model);
    bool ok = vdb_file_info(file, &size, &regular) && regular &&
              size == BLINK_HEADER_BYTES + VDB_BLINK_ROWS * PACKED_ROW_BYTES &&
              vdb_file_read_at(file, header, sizeof(header), 0) &&
              vdb_unpack_le(header, 8) == BLINK_HEADER_BYTES - 8 &&
              memcmp(header + 8, expected, sizeof(expected) - 1) == 0 &&
              load_packed_weights(model, (ModelInput){.file = file, .size = size}, BLINK_HEADER_BYTES, &hash);
    vdb_file_close(file);
    if (ok) {
        model->fingerprint = vdb_log_hash_value(&hash);
        model->fingerprint_valid = true;
    }
    return ok;
}

static bool load_builtin_blink(VdbEmbedding *model)
{
#ifdef VDB_BUILTIN_BLINK_BYTES
#ifdef _WIN32
    static const char module_anchor = 0;
    HMODULE module;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                            GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                            (LPCWSTR)(const void *)&module_anchor, &module)) {
        return false;
    }
    HRSRC resource = FindResource(module, TEXT("VDB_BLINK_MODEL"), RT_RCDATA);
    if (resource == NULL || SizeofResource(module, resource) != VDB_BUILTIN_BLINK_BYTES) {
        return false;
    }
    HGLOBAL loaded = LoadResource(module, resource);
    const unsigned char *bytes = loaded == NULL ? NULL : LockResource(loaded);
#else
    extern const unsigned char vdb_builtin_blink_data[VDB_BUILTIN_BLINK_BYTES];
    const unsigned char *bytes = vdb_builtin_blink_data;
#endif
    ModelInput input = {.bytes = bytes, .size = VDB_BUILTIN_BLINK_BYTES};
    return bytes != NULL && load_packed_model(model, input) && model->blink;
#else
    (void)model;
    return false;
#endif
}

VdbEmbedding *vdb_embedding_open(const char *path)
{
    VdbEmbedding *model = calloc(1, sizeof(*model));
    if (model == NULL) {
        fputs("Unable to allocate the embedding model.\n", stderr);
        return NULL;
    }
    if (strcmp(path, "--builtin") == 0) {
        if (load_builtin_blink(model)) {
            return model;
        }
#ifdef VDB_BUILTIN_BLINK_BYTES
        fputs("Unable to load the embedded Blink-8M model.\n", stderr);
#else
        fputs("This build has no embedded model. Supply a model file or asset directory.\n", stderr);
#endif
        vdb_embedding_close(model);
        return NULL;
    }
    VdbFile input = vdb_file_open(path, false);
    if (input != VDB_FILE_INVALID) {
        int64_t length;
        bool regular;
        if (vdb_file_info(input, &length, &regular) && regular) {
            bool ok = load_packed_model(model, (ModelInput){.file = input, .size = length});
            vdb_file_close(input);
            if (ok) {
                return model;
            }
            fprintf(stderr, "%s: invalid or incomplete packed embedding model.\n", path);
            vdb_embedding_close(model);
            return NULL;
        }
        vdb_file_close(input);
    }
    char *vocabulary = asset_path(path, "vocab.txt");
    if (vocabulary == NULL) {
        vdb_embedding_close(model);
        return NULL;
    }
    FILE *file = vdb_fopen(vocabulary, "rb");
    int open_error = errno;
    free(vocabulary);
    if (file == NULL && open_error == ENOENT) {
        if (load_blink_model(model, path)) {
            return model;
        }
        fprintf(stderr, "%s: unable to load static model assets or the supported Blink-8M checkpoint.\n", path);
    }
    if (file != NULL) {
        bool ok = load_vocabulary(model, file);
        fclose(file);
        if (ok) {
            file = open_asset(path, "model.safetensors");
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
    } else if (open_error != ENOENT) {
        errno = open_error;
        perror(path);
    }
    vdb_embedding_close(model);
    return NULL;
}

static bool write_packed_weights(VdbFile file, int64_t offset, const VdbEmbedding *model)
{
    size_t rows = vocabulary_rows(model);
    if (vdb_native_little_endian()) {
        return vdb_file_write_at(file, (const unsigned char *)model->weights, rows * PACKED_ROW_BYTES, offset);
    }
    unsigned char encoded[PACKED_ROW_BYTES];
    for (size_t row = 0; row < rows; ++row) {
        pack_weight_row(encoded, model->weights + row * VDB_TEXT_DIMENSIONS);
        if (!vdb_file_write_at(file, encoded, sizeof(encoded), offset)) {
            return false;
        }
        offset += PACKED_ROW_BYTES;
    }
    return true;
}

static bool write_packed_model(VdbFile file, const VdbEmbedding *model)
{
    size_t rows = vocabulary_rows(model);
    size_t length = 0;
    for (size_t row = 0; row < rows; ++row) {
        length += model->vocabulary[row].length + 1;
    }
    unsigned char *vocabulary = malloc(length);
    if (vocabulary == NULL) {
        return false;
    }
    unsigned char *cursor = vocabulary;
    for (size_t row = 0; row < rows; ++row) {
        const Token *token = &model->vocabulary[row];
        memcpy(cursor, token->text, token->length);
        cursor += token->length;
        *cursor++ = '\n';
    }

    unsigned char header[PACKED_HEADER_BYTES];
    memcpy(header, model->blink ? BLINK_MAGIC : MODEL_MAGIC, sizeof(MODEL_MAGIC));
    vdb_pack_le(header + 8, 8, rows);
    vdb_pack_le(header + 16, 8, VDB_TEXT_DIMENSIONS);
    vdb_pack_le(header + 24, 8, length);
    vdb_pack_le(header + 32, 8, vdb_embedding_fingerprint(model));
    bool ok = vdb_file_write_at(file, header, sizeof(header), 0) &&
              vdb_file_write_at(file, vocabulary, length, PACKED_HEADER_BYTES) &&
              write_packed_weights(file, PACKED_HEADER_BYTES + (int64_t)length, model);
    free(vocabulary);
    return ok;
}

bool vdb_embedding_pack(const char *source, const char *destination)
{
    if (vdb_path_exists(destination)) {
        errno = EEXIST;
        perror(destination);
        return false;
    }
    VdbEmbedding *model = vdb_embedding_open(source);
    if (model == NULL) {
        return false;
    }

    static const char suffix[] = ".tmp.XXXXXX";
    size_t length = strlen(destination);
    char *temporary = length <= SIZE_MAX - sizeof(suffix) ? malloc(length + sizeof(suffix)) : NULL;
    if (temporary == NULL) {
        fputs("Unable to allocate a temporary packed model path.\n", stderr);
        vdb_embedding_close(model);
        return false;
    }
    memcpy(temporary, destination, length);
    memcpy(temporary + length, suffix, sizeof(suffix));
    VdbFile file = vdb_file_temporary(temporary);
    if (file == VDB_FILE_INVALID) {
        perror(temporary);
        free(temporary);
        vdb_embedding_close(model);
        return false;
    }

    bool ok = write_packed_model(file, model) && vdb_file_sync(file);
    int error = ok ? 0 : errno;
    if (!vdb_file_close(file) && ok) {
        error = errno;
        ok = false;
    }
    if (ok) {
        ok = vdb_file_finish_create(temporary, destination, NULL);
        if (!ok) error = errno;
    } else {
        vdb_file_remove_temp(temporary);
    }
    free(temporary);
    vdb_embedding_close(model);
    if (!ok) {
        errno = error;
        perror(destination);
    }
    return ok;
}

static bool separator(unsigned cp)
{
    return cp <= 0x20 || (cp >= 0x7f && cp <= 0xa0) || cp == 0x1680 ||
           (cp >= 0x2000 && cp <= 0x200d) || cp == 0x2028 || cp == 0x2029 ||
           cp == 0x202f || cp == 0x205f || cp == 0x3000 || cp == 0xfeff;
}

static bool isolated(const VdbEmbedding *model, unsigned cp)
{
    if (cp < 0x80) {
        return (cp >= '!' && cp <= '/') || (cp >= ':' && cp <= '@') ||
               (cp >= '[' && cp <= '`') || (cp >= '{' && cp <= '~');
    }
    return model->blink ? vdb_blink_punctuation(cp) :
           (cp >= 0x2010 && cp <= 0x2027) || (cp >= 0x2030 && cp <= 0x205e) || (cp >= 0x3001 && cp <= 0x303f);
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
        width = vdb_read_scalar(begin, &cp);
        if (width == 0) {
            return -1;
        }
        end = begin + width;
        if (!(model->blink ? cp == ' ' : separator(cp))) {
            break;
        }
        begin = end;
    } while (true);

    if (model->blink && *begin == '[' && strncmp(begin, "[UNK]", 5) == 0) {
        *cursor = begin + 5;
        pieces[0] = (Piece){.id = 0, .begin = begin, .end = *cursor};
        return 1;
    }

    size_t scalars = 1;
    if (!isolated(model, cp)) {
        while (*end != '\0') {
            width = vdb_read_scalar(end, &cp);
            if (width == 0) {
                return -1;
            }
            if ((model->blink ? cp == ' ' : separator(cp)) || isolated(model, cp)) {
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
        const char *source = begin;
        if (!model->blink) {
            for (size_t i = 0; i < length; ++i) {
                char byte = begin[i];
                word[i] = byte >= 'A' && byte <= 'Z' ? (char)(byte + ('a' - 'A')) : byte;
            }
            source = word;
        }
        int count = 0;
        for (size_t offset = 0; offset < length;) {
            size_t stop = length;
            int id;
            for (;;) {
                id = find_token(model, source + offset, stop - offset, offset != 0);
                if (id >= 0) {
                    break;
                }
                do {
                    --stop;
                } while (stop > offset && ((unsigned char)source[stop] & 0xc0) == 0x80);
                if (stop == offset) {
                    pieces[0] = (Piece){.id = model->blink ? 0 : UNK_ID, .begin = begin, .end = end};
                    return 1;
                }
            }
            pieces[count++] = (Piece){.id = (uint16_t)id, .begin = begin + offset, .end = begin + stop};
            offset = stop;
        }
        return count;
    }
    pieces[0] = (Piece){.id = model->blink ? 0 : UNK_ID, .begin = begin, .end = end};
    return 1;
}

static bool pool(const VdbEmbedding *model, const uint16_t *tokens, size_t count, float *out)
{
    memset(out, 0, VDB_TEXT_DIMENSIONS * sizeof(*out));
    size_t known = 0;
    for (size_t i = 0; i < count; ++i) {
        if (model->blink && tokens[i] == 0) {
            continue;
        }
        ++known;
        const float *row = model->weights + (size_t)tokens[i] * VDB_TEXT_DIMENSIONS;
        for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
            out[axis] += row[axis];
        }
    }
    if (model->blink) {
        /* Model2Vec 0.6.1 averages first and accumulates the FP32 norm in
         * sixteen lanes before its final reduction. */
        enum { LANES = 16 };
        float squared[VDB_TEXT_DIMENSIONS], lanes[LANES] = {0};
        float divisor = known == 0 ? 1.0f : (float)known;
        for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
            out[axis] /= divisor;
            squared[axis] = out[axis] * out[axis];
        }
        for (size_t i = 0; i < VDB_TEXT_DIMENSIONS; i += LANES) {
            for (size_t lane = 0; lane < LANES; ++lane) {
                lanes[lane] += squared[i + lane];
            }
        }
        float sum = 0.0f;
        for (size_t lane = 0; lane < LANES; ++lane) {
            sum += lanes[lane];
        }
        if (!isfinite(sum)) {
            return false;
        }
        float norm = fmaxf(sqrtf(sum), 1e-12f);
        for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
            out[axis] /= norm;
        }
        return true;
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

static VdbEmbedStatus embed_text(const VdbEmbedding *model, const char *text,
                                 uint16_t *tokens, size_t limit, float *out)
{
    size_t count = 0;
    Piece pieces[MAX_WORD_SCALARS];
    int n;
    while ((n = next_pieces(model, &text, pieces)) > 0) {
        if ((size_t)n > limit - count) {
            if (!model->blink) {
                return VDB_EMBED_TOO_LONG;
            }
            n = (int)(limit - count);
        }
        for (int i = 0; i < n; ++i) {
            tokens[count++] = pieces[i].id;
        }
        if (model->blink && count == limit) {
            break;
        }
    }
    if (n < 0) {
        return VDB_EMBED_INVALID_UTF8;
    }
    if (count == 0 && !model->blink) {
        return VDB_EMBED_EMPTY;
    }
    return pool(model, tokens, count, out) ? VDB_EMBED_OK : VDB_EMBED_INVALID_NORM;
}

static VdbEmbedStatus embed_blink_text(const VdbEmbedding *model, const char *text, float *out)
{
    uint16_t tokens[VDB_BLINK_MAX_TOKENS];
    VdbBlinkText normalized;
    /* The reference first limits the input to six Unicode scalars per token. */
    VdbEmbedStatus status = vdb_blink_normalize(&normalized, text, false, VDB_BLINK_MAX_TOKENS * 6);
    if (status == VDB_EMBED_OK) {
        status = embed_text(model, normalized.bytes, tokens, VDB_BLINK_MAX_TOKENS, out);
    }
    vdb_blink_text_free(&normalized);
    return status;
}

VdbEmbedStatus vdb_embed_text(const VdbEmbedding *model, const char *text, float *out)
{
    if (model->blink) {
        return embed_blink_text(model, text, out);
    }
    uint16_t tokens[VDB_TEXT_MAX_TOKENS];
    return embed_text(model, text, tokens, VDB_TEXT_MAX_TOKENS, out);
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

static VdbEmbedStatus embed_chunks(const VdbEmbedding *model, const char *text, const VdbBlinkSpan *spans,
                                   size_t limit, VdbChunkSink sink, void *context)
{
    const char *cursor = text;
    uint16_t tokens[VDB_TEXT_MAX_TOKENS + MAX_WORD_SCALARS];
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
            size_t piece_begin = (size_t)(pieces[i].begin - text);
            size_t piece_end = (size_t)(pieces[i].end - text);
            if (count == 0) {
                begin = spans == NULL ? piece_begin : spans[piece_begin].begin;
            }
            tokens[count++] = pieces[i].id;
            end = spans == NULL ? piece_end : spans[piece_end - 1].end;
            /* A decomposed scalar can contribute to consecutive pieces. A
             * chunk boundary must stay between original source characters. */
            if (count >= limit && (spans == NULL || i + 1 == n ||
                                  spans[pieces[i + 1].begin - text].begin >= end)) {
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

VdbEmbedStatus vdb_embed_chunks(const VdbEmbedding *model, const char *text,
                               size_t limit, VdbChunkSink sink, void *context)
{
    if (limit == 0 || limit > VDB_TEXT_MAX_TOKENS) {
        return VDB_EMBED_TOO_LONG;
    }
    if (!model->blink) {
        return embed_chunks(model, text, NULL, limit, sink, context);
    }
    VdbBlinkText normalized;
    VdbEmbedStatus status = vdb_blink_normalize(&normalized, text, true, SIZE_MAX);
    if (status == VDB_EMBED_OK) {
        status = embed_chunks(model, normalized.bytes, normalized.spans, limit, sink, context);
    }
    vdb_blink_text_free(&normalized);
    return status;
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
        case VDB_EMBED_NO_MEMORY: return "Unable to allocate tokenizer storage";
    }
    return "Embedding failed";
}
