#include "doc_search.h"
#include "encoding.h"
#include "log_hash.h"
#include "store_file.h"

#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Version 1 stores header, text, passage ranges, vectors, and one checksum.
 * Version 2 stores checksummed metadata first, then checksummed FP32 vectors
 * and independently checksummed source/text pairs. IDs are one-based. */
enum {
    DOC_HEADER_SIZE = 48, DOC_FOOTER_SIZE = 8, DOC_RECORD_BYTES = 24,
    PASSAGE_BYTES = 24, VECTOR_BYTES = VDB_TEXT_DIMENSIONS * 4, BLOCK_ROWS = 256,
};
static const unsigned char DOC_MAGIC_V1[8] = {'V', 'D', 'B', 'D', 'O', 'C', 0, 1};
static const unsigned char DOC_MAGIC_V2[8] = {'V', 'D', 'B', 'D', 'O', 'C', 0, 2};

typedef struct {
    int64_t offset;
    size_t source_bytes;
    size_t text_bytes;
    uint64_t hash;
} DocumentRecord;

struct VdbDocumentPayload {
    VdbFile file;
    int64_t vector_offset;
    DocumentRecord *records;
};

typedef struct {
    VdbFile file;
    int64_t offset;
    VdbLogHash hash;
} DocumentStream;

static bool write_bytes(DocumentStream *stream, const void *data, size_t length)
{
    if (!vdb_file_write_at(stream->file, data, length, stream->offset)) {
        return false;
    }
    stream->offset += (int64_t)length;
    return true;
}

static bool write_part(DocumentStream *stream, const void *data, size_t length)
{
    if (!write_bytes(stream, data, length)) {
        return false;
    }
    vdb_log_hash_update(&stream->hash, data, length);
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

static bool file_length(uint64_t text_bytes, uint64_t documents, uint64_t passages,
                        bool lazy, int64_t *length)
{
    uint64_t fixed = DOC_HEADER_SIZE + DOC_FOOTER_SIZE;
    if (lazy) {
        fixed += DOC_FOOTER_SIZE;
        if (documents > ((uint64_t)INT64_MAX - fixed) / DOC_RECORD_BYTES) {
            return false;
        }
        fixed += documents * DOC_RECORD_BYTES;
    }
    const uint64_t maximum_payload = (uint64_t)INT64_MAX - fixed;
    if (text_bytes > maximum_payload || passages > (maximum_payload - text_bytes) /
                                                    (PASSAGE_BYTES + VECTOR_BYTES)) {
        return false;
    }
    *length = (int64_t)(fixed + text_bytes + passages * (PASSAGE_BYTES + VECTOR_BYTES));
    return true;
}

static bool write_checksum(DocumentStream *stream)
{
    unsigned char footer[DOC_FOOTER_SIZE];
    vdb_pack_le(footer, sizeof(footer), vdb_log_hash_value(&stream->hash));
    stream->hash = vdb_log_hash_start();
    return write_bytes(stream, footer, sizeof(footer));
}

static bool check_checksum(DocumentStream *stream)
{
    unsigned char footer[DOC_FOOTER_SIZE];
    if (!vdb_file_read_at(stream->file, footer, sizeof(footer), stream->offset)) {
        return false;
    }
    stream->offset += sizeof(footer);
    return vdb_log_hash_value(&stream->hash) == vdb_unpack_le(footer, sizeof(footer));
}

static bool write_directory(DocumentStream *stream, const VdbDocument *documents, size_t count)
{
    unsigned char block[BLOCK_ROWS * DOC_RECORD_BYTES];
    for (size_t row = 0; row < count;) {
        size_t rows = count - row < BLOCK_ROWS ? count - row : BLOCK_ROWS;
        for (size_t i = 0; i < rows; ++i) {
            const VdbDocument *document = documents + row + i;
            size_t source = strlen(document->source) + 1;
            size_t text = strlen(document->text) + 1;
            VdbLogHash hash = vdb_log_hash_start();
            vdb_log_hash_update(&hash, (const unsigned char *)document->source, source);
            vdb_log_hash_update(&hash, (const unsigned char *)document->text, text);
            unsigned char *bytes = block + i * DOC_RECORD_BYTES;
            vdb_pack_le(bytes, 8, source);
            vdb_pack_le(bytes + 8, 8, text);
            vdb_pack_le(bytes + 16, 8, vdb_log_hash_value(&hash));
        }
        if (!write_part(stream, block, rows * DOC_RECORD_BYTES)) {
            return false;
        }
        row += rows;
    }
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
    if (!file_length(text_bytes, index->document_count, index->vectors.count, true, &length)) {
        errno = EOVERFLOW;
        return false;
    }

    unsigned char header[DOC_HEADER_SIZE];
    memcpy(header, DOC_MAGIC_V2, sizeof(DOC_MAGIC_V2));
    vdb_pack_le(header + 8, 8, fingerprint);
    vdb_pack_le(header + 16, 8, index->document_count);
    vdb_pack_le(header + 24, 8, index->vectors.count);
    vdb_pack_le(header + 32, 8, text_bytes);
    vdb_pack_le(header + 40, 8, VDB_TEXT_DIMENSIONS);
    DocumentStream stream = {.file = file, .hash = vdb_log_hash_start()};
    if (!write_part(&stream, header, sizeof(header)) ||
        !write_directory(&stream, documents, index->document_count) ||
        !write_passages(&stream, index) || !write_checksum(&stream) ||
        !write_vectors(&stream, &index->vectors) || !write_checksum(&stream)) {
        return false;
    }
    for (size_t i = 0; i < index->document_count; ++i) {
        if (!write_bytes(&stream, documents[i].source, strlen(documents[i].source) + 1) ||
            !write_bytes(&stream, documents[i].text, strlen(documents[i].text) + 1)) {
            return false;
        }
    }
    if (stream.offset != length) {
        errno = EIO;
        return false;
    }
    return true;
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
    if (ok) {
        ok = vdb_file_finish_create(temporary, path, NULL);
        if (!ok) error = errno;
    } else {
        vdb_file_remove_temp(temporary);
    }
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

static bool read_directory(DocumentStream *reader, VdbSavedDocumentIndex *saved, int64_t text_offset,
                           uint64_t text_bytes)
{
    unsigned char block[BLOCK_ROWS * DOC_RECORD_BYTES];
    const size_t count = saved->index.document_count;
    for (size_t row = 0; row < count;) {
        size_t rows = count - row < BLOCK_ROWS ? count - row : BLOCK_ROWS;
        if (!read_part(reader, block, rows * DOC_RECORD_BYTES)) {
            return false;
        }
        for (size_t i = 0; i < rows; ++i) {
            const unsigned char *bytes = block + i * DOC_RECORD_BYTES;
            uint64_t source = vdb_unpack_le(bytes, 8);
            uint64_t text = vdb_unpack_le(bytes + 8, 8);
            if (source < 2 || source > text_bytes || text == 0 || text > text_bytes - source) {
                return false;
            }
            saved->payload->records[row + i] = (DocumentRecord){
                .offset = text_offset, .source_bytes = (size_t)source, .text_bytes = (size_t)text,
                .hash = vdb_unpack_le(bytes + 16, 8),
            };
            text_offset += (int64_t)(source + text);
            text_bytes -= source + text;
        }
        row += rows;
    }
    return text_bytes == 0;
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
                text_length = saved->payload != NULL ? saved->payload->records[previous].text_bytes - 1
                                                     : strlen(saved->documents[previous].text);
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
    if (saved->payload != NULL) {
        if (saved->payload->file != VDB_FILE_INVALID) {
            vdb_file_close(saved->payload->file);
        }
        if (saved->documents != NULL) {
            for (size_t row = 0; row < saved->index.document_count; ++row) {
                free((void *)saved->documents[row].source);
            }
        }
        free(saved->payload->records);
        free(saved->payload);
    }
    vdb_document_index_free(&saved->index);
    free(saved->documents);
    free(saved->text);
    *saved = (VdbSavedDocumentIndex){0};
}

bool vdb_saved_document_load_vectors(VdbSavedDocumentIndex *saved)
{
    VdbData *data = &saved->index.vectors;
    if (data->vectors != NULL) {
        return true;
    }
    const VdbDocumentPayload *payload = saved->payload;
    DocumentStream reader = {.file = payload->file, .offset = payload->vector_offset,
                             .hash = vdb_log_hash_start()};
    data->vectors = malloc(data->count * VECTOR_BYTES);
    if (data->vectors != NULL && read_vectors(&reader, data) && check_checksum(&reader)) {
        return true;
    }
    fputs("Unable to read and validate document index vectors.\n", stderr);
    free(data->vectors);
    data->vectors = NULL;
    return false;
}

bool vdb_saved_document_load_text(VdbSavedDocumentIndex *saved, size_t document)
{
    if (document >= saved->index.document_count) {
        return false;
    }
    VdbDocument *target = &saved->documents[document];
    if (target->source != NULL) {
        return true;
    }

    const VdbDocumentPayload *payload = saved->payload;
    const DocumentRecord *record = &payload->records[document];
    size_t length = record->source_bytes + record->text_bytes;
    char *bytes = malloc(length);
    DocumentStream reader = {.file = payload->file, .offset = record->offset,
                             .hash = vdb_log_hash_start()};
    if (bytes == NULL || !read_part(&reader, bytes, length) ||
        vdb_log_hash_value(&reader.hash) != record->hash ||
        memchr(bytes, '\0', record->source_bytes) != bytes + record->source_bytes - 1 ||
        memchr(bytes + record->source_bytes, '\0', record->text_bytes) != bytes + length - 1) {
        fputs("Unable to read and validate document index text.\n", stderr);
        free(bytes);
        return false;
    }
    *target = (VdbDocument){.source = bytes, .text = bytes + record->source_bytes};
    return true;
}

static bool read_lazy_index(DocumentStream *reader, VdbSavedDocumentIndex *saved, int64_t text_offset,
                            uint64_t text_bytes)
{
    VdbDocumentPayload *payload = malloc(sizeof(*payload));
    if (payload == NULL) {
        return false;
    }
    *payload = (VdbDocumentPayload){.file = VDB_FILE_INVALID};
    saved->payload = payload;
    payload->records = malloc(saved->index.document_count * sizeof(*payload->records));
    if (payload->records == NULL || !read_directory(reader, saved, text_offset, text_bytes) ||
        !read_passages(reader, saved) || !check_checksum(reader)) {
        return false;
    }
    payload->vector_offset = reader->offset;
    payload->file = reader->file;
    return true;
}

static bool read_index(VdbSavedDocumentIndex *saved, VdbFile file, uint64_t fingerprint)
{
    DocumentStream reader = {.file = file, .hash = vdb_log_hash_start()};
    int64_t length, expected;
    bool regular;
    unsigned char header[DOC_HEADER_SIZE];
    if (!vdb_file_info(file, &length, &regular) || !regular ||
        length < DOC_HEADER_SIZE + DOC_FOOTER_SIZE || !read_part(&reader, header, sizeof(header)) ||
        vdb_unpack_le(header + 40, 8) != VDB_TEXT_DIMENSIONS) {
        return false;
    }
    bool lazy = memcmp(header, DOC_MAGIC_V2, sizeof(DOC_MAGIC_V2)) == 0;
    if (!lazy && memcmp(header, DOC_MAGIC_V1, sizeof(DOC_MAGIC_V1)) != 0) {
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
        !file_length(text_bytes, documents, passages, lazy, &expected) || length != expected ||
        (uint64_t)(size_t)text_bytes != text_bytes ||
        documents > SIZE_MAX / sizeof(VdbDocument) || documents > SIZE_MAX / sizeof(DocumentRecord) ||
        passages > SIZE_MAX / sizeof(VdbPassage) ||
        passages > SIZE_MAX / sizeof(uint64_t) || passages > SIZE_MAX / VECTOR_BYTES) {
        return false;
    }

    VdbDocumentIndex *index = &saved->index;
    index->document_count = (size_t)documents;
    index->vectors.dimensions = VDB_TEXT_DIMENSIONS;
    index->vectors.count = (size_t)passages;
    saved->documents = calloc((size_t)documents, sizeof(*saved->documents));
    index->passages = malloc((size_t)passages * sizeof(*index->passages));
    index->vectors.ids = malloc((size_t)passages * sizeof(*index->vectors.ids));
    if (saved->documents == NULL || index->passages == NULL || index->vectors.ids == NULL) {
        return false;
    }
    if (lazy) {
        return read_lazy_index(&reader, saved, length - (int64_t)text_bytes, text_bytes);
    }
    index->vectors.vectors = malloc((size_t)passages * VECTOR_BYTES);
    return index->vectors.vectors != NULL &&
           read_documents(&reader, saved, (size_t)text_bytes) && read_passages(&reader, saved) &&
           read_vectors(&reader, &index->vectors) && check_checksum(&reader);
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
    if (!ok || saved->payload == NULL) {
        vdb_file_close(file);
    }
    if (!ok) {
        fprintf(stderr, "%s: unable to open a complete, compatible document index.\n", path);
        vdb_saved_document_index_close(saved);
    }
    return ok;
}
