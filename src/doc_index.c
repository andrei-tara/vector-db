#include "doc_search.h"
#include "encoding.h"
#include "log_hash.h"
#include "store_file.h"

#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Little-endian header, NUL-terminated source/text pairs, passage ranges,
 * contiguous FP32 vectors, and an XXH64 footer covering all preceding bytes.
 * Passage IDs are implicit and one-based. */
enum {
    DOC_HEADER_SIZE = 48, DOC_FOOTER_SIZE = 8,
    PASSAGE_BYTES = 24, VECTOR_BYTES = VDB_TEXT_DIMENSIONS * 4, BLOCK_ROWS = 256,
};
static const unsigned char DOC_MAGIC[8] = {'V', 'D', 'B', 'D', 'O', 'C', 0, 1};

typedef struct {
    VdbFile file;
    int64_t offset;
    VdbLogHash hash;
} DocumentStream;

static bool write_part(DocumentStream *stream, const void *data, size_t length)
{
    if (!vdb_file_write_at(stream->file, data, length, stream->offset)) {
        return false;
    }
    vdb_log_hash_update(&stream->hash, data, length);
    stream->offset += (int64_t)length;
    return true;
}

static bool read_part(DocumentStream *stream, void *data, size_t length)
{
    if (!vdb_file_read_at(stream->file, data, length, stream->offset)) {
        return false;
    }
    vdb_log_hash_update(&stream->hash, data, length);
    stream->offset += (int64_t)length;
    return true;
}

static bool file_length(uint64_t text_bytes, uint64_t passages, int64_t *length)
{
    const uint64_t maximum_payload = (uint64_t)INT64_MAX - DOC_HEADER_SIZE - DOC_FOOTER_SIZE;
    if (text_bytes > maximum_payload || passages > (maximum_payload - text_bytes) /
                                                    (PASSAGE_BYTES + VECTOR_BYTES)) {
        return false;
    }
    *length = (int64_t)(DOC_HEADER_SIZE + text_bytes + passages * (PASSAGE_BYTES + VECTOR_BYTES) +
                       DOC_FOOTER_SIZE);
    return true;
}

static bool write_passages(DocumentStream *stream, const VdbDocumentIndex *index)
{
    unsigned char block[BLOCK_ROWS * PASSAGE_BYTES];
    for (size_t row = 0; row < index->vectors.count;) {
        size_t count = index->vectors.count - row;
        if (count > BLOCK_ROWS) {
            count = BLOCK_ROWS;
        }
        for (size_t i = 0; i < count; ++i) {
            const VdbPassage *passage = index->passages + row + i;
            unsigned char *bytes = block + i * PASSAGE_BYTES;
            vdb_pack_le(bytes, 8, passage->document);
            vdb_pack_le(bytes + 8, 8, passage->begin);
            vdb_pack_le(bytes + 16, 8, passage->end);
        }
        if (!write_part(stream, block, count * PASSAGE_BYTES)) {
            return false;
        }
        row += count;
    }
    return true;
}

static bool write_vectors(DocumentStream *stream, const VdbData *data)
{
    if (vdb_native_little_endian()) {
        for (size_t row = 0; row < data->count;) {
            size_t count = data->count - row;
            if (count > BLOCK_ROWS) {
                count = BLOCK_ROWS;
            }
            if (!write_part(stream, data->vectors + row * VDB_TEXT_DIMENSIONS, count * VECTOR_BYTES)) {
                return false;
            }
            row += count;
        }
    } else {
        unsigned char encoded[VECTOR_BYTES];
        for (size_t row = 0; row < data->count; ++row) {
            for (size_t axis = 0; axis < VDB_TEXT_DIMENSIONS; ++axis) {
                uint32_t bits;
                memcpy(&bits, data->vectors + row * VDB_TEXT_DIMENSIONS + axis, sizeof(bits));
                vdb_pack_le(encoded + 4 * axis, 4, bits);
            }
            if (!write_part(stream, encoded, sizeof(encoded))) {
                return false;
            }
        }
    }
    return true;
}

static bool write_index(VdbFile file, const VdbDocumentIndex *index, const VdbDocument *documents,
                        uint64_t fingerprint)
{
    uint64_t text_bytes = 0;
    for (size_t i = 0; i < index->document_count; ++i) {
        size_t source = strlen(documents[i].source) + 1;
        size_t text = strlen(documents[i].text) + 1;
        if (source > UINT64_MAX - text_bytes || text > UINT64_MAX - text_bytes - source) {
            errno = EOVERFLOW;
            return false;
        }
        text_bytes += (uint64_t)source + text;
    }
    int64_t length;
    if (!file_length(text_bytes, index->vectors.count, &length)) {
        errno = EOVERFLOW;
        return false;
    }

    unsigned char header[DOC_HEADER_SIZE], footer[DOC_FOOTER_SIZE];
    memcpy(header, DOC_MAGIC, sizeof(DOC_MAGIC));
    vdb_pack_le(header + 8, 8, fingerprint);
    vdb_pack_le(header + 16, 8, index->document_count);
    vdb_pack_le(header + 24, 8, index->vectors.count);
    vdb_pack_le(header + 32, 8, text_bytes);
    vdb_pack_le(header + 40, 8, VDB_TEXT_DIMENSIONS);
    DocumentStream stream = {.file = file, .hash = vdb_log_hash_start()};
    if (!write_part(&stream, header, sizeof(header))) {
        return false;
    }
    for (size_t i = 0; i < index->document_count; ++i) {
        if (!write_part(&stream, documents[i].source, strlen(documents[i].source) + 1) ||
            !write_part(&stream, documents[i].text, strlen(documents[i].text) + 1)) {
            return false;
        }
    }
    if (!write_passages(&stream, index) || !write_vectors(&stream, &index->vectors)) {
        return false;
    }
    if (stream.offset != length - DOC_FOOTER_SIZE) {
        errno = EIO;
        return false;
    }
    vdb_pack_le(footer, sizeof(footer), vdb_log_hash_value(&stream.hash));
    return vdb_file_write_at(file, footer, sizeof(footer), stream.offset);
}

bool vdb_document_index_save(const char *path, const VdbDocumentIndex *index,
                             const VdbDocument *documents, uint64_t fingerprint)
{
    static const char suffix[] = ".tmp.XXXXXX";
    size_t length = strlen(path);
    char *temporary = length <= SIZE_MAX - sizeof(suffix) ? malloc(length + sizeof(suffix)) : NULL;
    if (temporary == NULL) {
        fputs("Unable to allocate a temporary index path.\n", stderr);
        return false;
    }
    memcpy(temporary, path, length);
    memcpy(temporary + length, suffix, sizeof(suffix));
    VdbFile file = vdb_file_temporary(temporary);
    if (file == VDB_FILE_INVALID) {
        perror(temporary);
        free(temporary);
        return false;
    }

    bool ok = write_index(file, index, documents, fingerprint) && vdb_file_sync(file);
    int error = ok ? 0 : errno;
    if (!vdb_file_close(file) && ok) {
        error = errno;
        ok = false;
    }
    if (ok && !vdb_file_publish(temporary, path)) {
        error = errno;
        ok = false;
    }
    vdb_file_remove_temp(temporary);
    free(temporary);
    if (!ok) {
        errno = error;
        perror(path);
    }
    return ok;
}

static bool read_documents(DocumentStream *reader, VdbSavedDocumentIndex *saved, size_t length)
{
    saved->text = malloc(length);
    if (saved->text == NULL || !read_part(reader, saved->text, length)) {
        return false;
    }

    char *cursor = saved->text;
    const char *end = cursor + length;
    for (size_t i = 0; i < saved->index.document_count; ++i) {
        const char *source = cursor;
        char *separator = memchr(cursor, '\0', (size_t)(end - cursor));
        if (separator == NULL || separator == cursor) {
            return false;
        }
        cursor = separator + 1;
        const char *text = cursor;
        separator = memchr(cursor, '\0', (size_t)(end - cursor));
        if (separator == NULL) {
            return false;
        }
        saved->documents[i] = (VdbDocument){.source = source, .text = text};
        cursor = separator + 1;
    }
    return cursor == end;
}

static bool read_passages(DocumentStream *reader, VdbSavedDocumentIndex *saved)
{
    unsigned char block[BLOCK_ROWS * PASSAGE_BYTES];
    size_t previous = SIZE_MAX, last_end = 0, text_length = 0;
    for (size_t row = 0; row < saved->index.vectors.count;) {
        size_t count = saved->index.vectors.count - row;
        if (count > BLOCK_ROWS) {
            count = BLOCK_ROWS;
        }
        if (!read_part(reader, block, count * PASSAGE_BYTES)) {
            return false;
        }
        for (size_t i = 0; i < count; ++i) {
            const unsigned char *bytes = block + i * PASSAGE_BYTES;
            uint64_t document = vdb_unpack_le(bytes, 8);
            uint64_t begin = vdb_unpack_le(bytes + 8, 8);
            uint64_t end = vdb_unpack_le(bytes + 16, 8);
            if (document >= saved->index.document_count ||
                (previous != SIZE_MAX && document < previous)) {
                return false;
            }
            if (document != previous) {
                previous = (size_t)document;
                text_length = strlen(saved->documents[previous].text);
                last_end = 0;
            }
            if (begin < last_end || end <= begin || end > text_length) {
                return false;
            }
            saved->index.passages[row + i] =
                (VdbPassage){.document = previous, .begin = (size_t)begin, .end = (size_t)end};
            saved->index.vectors.ids[row + i] = (uint64_t)(row + i) + 1;
            last_end = (size_t)end;
        }
        row += count;
    }
    return true;
}

static bool read_vectors(DocumentStream *reader, VdbData *data)
{
    bool little_endian = vdb_native_little_endian();
    for (size_t row = 0; row < data->count;) {
        size_t count = data->count - row;
        if (count > BLOCK_ROWS) {
            count = BLOCK_ROWS;
        }
        float *block = data->vectors + row * VDB_TEXT_DIMENSIONS;
        if (!read_part(reader, block, count * VECTOR_BYTES)) {
            return false;
        }
        for (size_t i = 0; i < count * VDB_TEXT_DIMENSIONS; ++i) {
            if (!little_endian) {
                uint32_t bits = (uint32_t)vdb_unpack_le((const unsigned char *)(block + i), 4);
                memcpy(block + i, &bits, sizeof(bits));
            }
            if (!isfinite(block[i])) {
                return false;
            }
        }
        row += count;
    }
    return true;
}

void vdb_saved_document_index_close(VdbSavedDocumentIndex *saved)
{
    vdb_document_index_free(&saved->index);
    free(saved->documents);
    free(saved->text);
    *saved = (VdbSavedDocumentIndex){0};
}

static bool read_index(VdbSavedDocumentIndex *saved, VdbFile file, uint64_t fingerprint)
{
    DocumentStream reader = {.file = file, .hash = vdb_log_hash_start()};
    int64_t length, expected;
    bool regular;
    unsigned char header[DOC_HEADER_SIZE], footer[DOC_FOOTER_SIZE];
    if (!vdb_file_info(file, &length, &regular) || !regular ||
        length < DOC_HEADER_SIZE + DOC_FOOTER_SIZE || !read_part(&reader, header, sizeof(header)) ||
        memcmp(header, DOC_MAGIC, sizeof(DOC_MAGIC)) != 0 ||
        vdb_unpack_le(header + 40, 8) != VDB_TEXT_DIMENSIONS) {
        return false;
    }
    if (vdb_unpack_le(header + 8, 8) != fingerprint) {
        fputs("Document index was built with a different embedding model or tokenizer.\n", stderr);
        return false;
    }
    uint64_t documents = vdb_unpack_le(header + 16, 8);
    uint64_t passages = vdb_unpack_le(header + 24, 8);
    uint64_t text_bytes = vdb_unpack_le(header + 32, 8);
    if (documents == 0 || documents > text_bytes / 3 || passages == 0 ||
        !file_length(text_bytes, passages, &expected) || length != expected ||
        (uint64_t)(size_t)text_bytes != text_bytes ||
        documents > SIZE_MAX / sizeof(VdbDocument) || passages > SIZE_MAX / sizeof(VdbPassage) ||
        passages > SIZE_MAX / sizeof(uint64_t) || passages > SIZE_MAX / VECTOR_BYTES) {
        return false;
    }

    VdbDocumentIndex *index = &saved->index;
    index->document_count = (size_t)documents;
    index->vectors.dimensions = VDB_TEXT_DIMENSIONS;
    index->vectors.count = (size_t)passages;
    saved->documents = malloc((size_t)documents * sizeof(*saved->documents));
    index->passages = malloc((size_t)passages * sizeof(*index->passages));
    index->vectors.ids = malloc((size_t)passages * sizeof(*index->vectors.ids));
    index->vectors.vectors = malloc((size_t)passages * VECTOR_BYTES);
    return saved->documents != NULL && index->passages != NULL &&
           index->vectors.ids != NULL && index->vectors.vectors != NULL &&
           read_documents(&reader, saved, (size_t)text_bytes) && read_passages(&reader, saved) &&
           read_vectors(&reader, &index->vectors) &&
           vdb_file_read_at(file, footer, sizeof(footer), reader.offset) &&
           vdb_log_hash_value(&reader.hash) == vdb_unpack_le(footer, sizeof(footer));
}

bool vdb_saved_document_index_open(VdbSavedDocumentIndex *saved, const char *path,
                                  uint64_t fingerprint)
{
    *saved = (VdbSavedDocumentIndex){0};
    VdbFile file = vdb_file_open(path, false);
    if (file == VDB_FILE_INVALID) {
        perror(path);
        return false;
    }
    bool ok = read_index(saved, file, fingerprint);
    vdb_file_close(file);
    if (!ok) {
        fprintf(stderr, "%s: unable to open a complete, compatible document index.\n", path);
        vdb_saved_document_index_close(saved);
    }
    return ok;
}
