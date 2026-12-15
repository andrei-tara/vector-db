#include "vector_db.h"
#include "embed.h"
#include "encoding.h"
#include "log_hash.h"
#include "sdk_internal.h"
#include "store_file.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

/* Append-only collection. A checksummed header pins the model and chunk
 * size. Each frame has a checksummed directory entry, UTF-8 text, chunks
 * (byte ranges and little-endian FP32), and a payload checksum. An empty
 * frame is a tombstone. Readers recognize a partial final frame by length. */
enum { HEADER_BYTES = 32, FRAME_BYTES = 40, CHECKSUM_BYTES = 8,
       CHUNK_BYTES = 16 + VDB_TEXT_DIMENSIONS * 4 };
static const unsigned char MAGIC[8] = {'V', 'D', 'B', 'C', 'O', 'L', 1, 0};

typedef struct {
    size_t begin;
    size_t end;
    float vector[VDB_TEXT_DIMENSIONS];
} Chunk;

typedef struct {
    uint64_t id;
    uint32_t tag;
    char *text;
    Chunk *chunks;
    size_t count;
    size_t capacity;
} Document;

struct VdbCollection {
    char *path;
    VdbEmbedding *model;
    size_t chunk_tokens;
    Document *documents;
    size_t count;
    size_t capacity;
    int64_t end;
};

static uint64_t digest(const unsigned char *bytes, size_t length)
{
    VdbLogHash hash = vdb_log_hash_start();
    vdb_log_hash_update(&hash, bytes, length);
    return vdb_log_hash_value(&hash);
}

static void free_document(Document *document)
{
    free(document->text);
    free(document->chunks);
}

static void *grow_array(void *array, size_t *capacity, size_t element_bytes)
{
    size_t next = *capacity == 0 ? 8 : *capacity * 2;
    if (next < *capacity || next > SIZE_MAX / element_bytes) {
        return NULL;
    }
    void *grown = realloc(array, next * element_bytes);
    if (grown != NULL) {
        *capacity = next;
    }
    return grown;
}

static size_t find_document(const VdbCollection *collection, uint64_t id)
{
    size_t low = 0, high = collection->count;
    while (low < high) {
        size_t mid = low + (high - low) / 2;
        if (collection->documents[mid].id < id) {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    return low;
}

static bool exists(const VdbCollection *collection, size_t row, uint64_t id)
{
    return row < collection->count && collection->documents[row].id == id;
}

static bool reserve_document(VdbCollection *collection, size_t row, const Document *document)
{
    if (document->text == NULL || exists(collection, row, document->id) ||
        collection->count < collection->capacity) {
        return true;
    }
    Document *grown = grow_array(collection->documents, &collection->capacity, sizeof(Document));
    if (grown == NULL) {
        return false;
    }
    collection->documents = grown;
    return true;
}

static void apply_document(VdbCollection *collection, size_t row, Document *document)
{
    Document *slot = collection->documents == NULL ? NULL : collection->documents + row;
    bool present = exists(collection, row, document->id);
    if (present) {
        free_document(slot);
    }
    if (document->text == NULL) {
        if (present) {
            memmove(slot, slot + 1, (--collection->count - row) * sizeof(*slot));
        }
        return;
    }
    if (!present) {
        if (row < collection->count) {
            memmove(slot + 1, slot, (collection->count - row) * sizeof(*slot));
        }
        ++collection->count;
    }
    *slot = *document;
    *document = (Document){0};
}

static bool create_file(const VdbCollection *collection)
{
    static const char suffix[] = ".tmp.XXXXXX";
    size_t length = strlen(collection->path);
    char *temporary = length <= SIZE_MAX - sizeof(suffix) ? malloc(length + sizeof(suffix)) : NULL;
    if (temporary == NULL) {
        return false;
    }
    memcpy(temporary, collection->path, length);
    memcpy(temporary + length, suffix, sizeof(suffix));
    VdbFile file = vdb_file_temporary(temporary);
    if (file == VDB_FILE_INVALID) {
        free(temporary);
        return false;
    }
    unsigned char header[HEADER_BYTES];
    memcpy(header, MAGIC, sizeof(MAGIC));
    vdb_pack_le(header + 8, 8, vdb_embedding_fingerprint(collection->model));
    vdb_pack_le(header + 16, 8, collection->chunk_tokens);
    vdb_pack_le(header + 24, 8, digest(header, 24));
    bool ok = vdb_file_write_at(file, header, sizeof(header), 0) && vdb_file_sync(file);
    bool closed = vdb_file_close(file);
    ok = ok && closed && vdb_file_publish(temporary, collection->path);
    (void)vdb_file_remove_temp(temporary);
    free(temporary);
    return ok;
}

static bool payload_bytes(uint64_t text, uint64_t chunks, size_t *bytes)
{
    size_t maximum = SIZE_MAX < (uint64_t)INT64_MAX ? SIZE_MAX : (size_t)INT64_MAX;
    maximum -= FRAME_BYTES + CHECKSUM_BYTES;
    if (text > maximum || chunks > (maximum - (size_t)text) / CHUNK_BYTES ||
        chunks > SIZE_MAX / sizeof(Chunk)) {
        return false;
    }
    *bytes = (size_t)text + (size_t)chunks * CHUNK_BYTES;
    return true;
}

static bool decode_chunk(Chunk *chunk, const unsigned char *bytes, size_t text)
{
    uint64_t begin = vdb_unpack_le(bytes, 8), end = vdb_unpack_le(bytes + 8, 8);
    if (begin >= end || end >= text) {
        return false;
    }
    chunk->begin = (size_t)begin;
    chunk->end = (size_t)end;
    for (size_t i = 0; i < VDB_TEXT_DIMENSIONS; ++i) {
        uint32_t bits = (uint32_t)vdb_unpack_le(bytes + 16 + i * 4, 4);
        memcpy(chunk->vector + i, &bits, sizeof(bits));
        if (!isfinite(chunk->vector[i])) {
            return false;
        }
    }
    return true;
}

static VdbStatus read_payload(VdbFile file, int64_t offset, Document *document,
                              size_t text, size_t bytes)
{
    unsigned char *payload = malloc(bytes + CHECKSUM_BYTES);
    if (payload == NULL) {
        return VDB_ALLOCATION_FAILED;
    }
    VdbStatus status = VDB_CORRUPT_COLLECTION;
    if (vdb_file_read_at(file, payload, bytes + CHECKSUM_BYTES, offset) &&
        vdb_unpack_le(payload + bytes, CHECKSUM_BYTES) == digest(payload, bytes)) {
        if (text == 0) {
            status = VDB_OK;
        } else if (payload[text - 1] == 0 && memchr(payload, 0, text - 1) == NULL) {
            document->text = malloc(text);
            document->chunks = malloc(document->count * sizeof(Chunk));
            if (document->text == NULL || document->chunks == NULL) {
                status = VDB_ALLOCATION_FAILED;
            } else {
                memcpy(document->text, payload, text);
                status = VDB_OK;
                for (size_t i = 0; i < document->count; ++i) {
                    if (!decode_chunk(document->chunks + i, payload + text + i * CHUNK_BYTES, text)) {
                        status = VDB_CORRUPT_COLLECTION;
                        break;
                    }
                }
            }
        }
    }
    free(payload);
    return status;
}

/* Called with the file locked. Apply only complete frames and advance the
 * cursor after each successful apply. A writer can trim any partial tail. */
static VdbStatus catch_up(VdbCollection *collection, VdbFile file, int64_t *length)
{
    unsigned char header[HEADER_BYTES];
    bool regular;
    if (!vdb_file_info(file, length, &regular) || !regular || *length < collection->end ||
        !vdb_file_read_at(file, header, sizeof(header), 0) ||
        memcmp(header, MAGIC, sizeof(MAGIC)) != 0 || vdb_unpack_le(header + 24, 8) != digest(header, 24)) {
        return VDB_CORRUPT_COLLECTION;
    }
    if (vdb_unpack_le(header + 8, 8) != vdb_embedding_fingerprint(collection->model)) {
        return VDB_MODEL_FAILED;
    }
    uint64_t tokens = vdb_unpack_le(header + 16, 8);
    if (tokens == 0 || tokens > VDB_TEXT_MAX_TOKENS ||
        (collection->chunk_tokens != 0 && tokens != collection->chunk_tokens)) {
        return VDB_CORRUPT_COLLECTION;
    }
    collection->chunk_tokens = (size_t)tokens;
    while (*length - collection->end >= FRAME_BYTES) {
        unsigned char frame[FRAME_BYTES];
        if (!vdb_file_read_at(file, frame, sizeof(frame), collection->end) ||
            vdb_unpack_le(frame + 32, 8) != digest(frame, 32)) {
            return VDB_CORRUPT_COLLECTION;
        }
        uint64_t text = vdb_unpack_le(frame + 8, 8), chunks = vdb_unpack_le(frame + 16, 8);
        uint32_t tag = (uint32_t)vdb_unpack_le(frame + 24, 4);
        size_t bytes;
        if (!payload_bytes(text, chunks, &bytes) || vdb_unpack_le(frame + 28, 4) != 0 ||
            (text == 0 ? chunks != 0 || tag != 0 : text < 2 || chunks == 0)) {
            return VDB_CORRUPT_COLLECTION;
        }
        int64_t offset = collection->end + FRAME_BYTES;
        if ((uint64_t)(*length - offset) < bytes + CHECKSUM_BYTES) {
            break;
        }
        Document document = {.id = vdb_unpack_le(frame, 8), .tag = tag, .count = (size_t)chunks};
        VdbStatus status = read_payload(file, offset, &document, (size_t)text, bytes);
        if (status == VDB_OK) {
            size_t row = find_document(collection, document.id);
            if (reserve_document(collection, row, &document)) {
                apply_document(collection, row, &document);
                collection->end = offset + (int64_t)(bytes + CHECKSUM_BYTES);
            } else {
                status = VDB_ALLOCATION_FAILED;
            }
        }
        free_document(&document);
        if (status != VDB_OK) {
            return status;
        }
    }
    return VDB_OK;
}

static VdbFile open_locked(const VdbCollection *collection, bool writable)
{
    VdbFile file = vdb_file_open(collection->path, writable);
    if (file != VDB_FILE_INVALID && !vdb_file_lock(file, writable)) {
        vdb_file_close(file);
        return VDB_FILE_INVALID;
    }
    return file;
}

static VdbStatus refresh(VdbCollection *collection)
{
    vdb_sdk_lock_files();
    VdbFile file = open_locked(collection, false);
    VdbStatus status = VDB_OPEN_FAILED;
    if (file != VDB_FILE_INVALID) {
        int64_t length;
        status = catch_up(collection, file, &length);
        vdb_file_close(file);
    }
    vdb_sdk_unlock_files();
    return status;
}

VdbStatus vdb_collection_open(const char *path, size_t chunk_tokens, VdbCollection **out)
{
    if (out == NULL) {
        return VDB_INVALID_ARGUMENT;
    }
    *out = NULL;
    if (path == NULL || *path == '\0' || chunk_tokens > VDB_TEXT_MAX_TOKENS) {
        return VDB_INVALID_ARGUMENT;
    }
    VdbCollection *collection = calloc(1, sizeof(*collection));
    if (collection == NULL) {
        return VDB_ALLOCATION_FAILED;
    }
    size_t length = strlen(path) + 1;
    collection->path = malloc(length);
    if (collection->path == NULL) {
        vdb_collection_close(collection);
        return VDB_ALLOCATION_FAILED;
    }
    memcpy(collection->path, path, length);
    collection->model = vdb_embedding_open("--builtin");
    if (collection->model == NULL) {
        vdb_collection_close(collection);
        return VDB_MODEL_FAILED;
    }
    collection->end = HEADER_BYTES;
    collection->chunk_tokens = chunk_tokens;
    VdbStatus status = chunk_tokens == 0 ? refresh(collection)
                                        : (create_file(collection) ? VDB_OK : VDB_WRITE_FAILED);
    if (status != VDB_OK) {
        vdb_collection_close(collection);
        return status;
    }
    *out = collection;
    return VDB_OK;
}

void vdb_collection_close(VdbCollection *collection)
{
    if (collection != NULL) {
        for (size_t i = 0; i < collection->count; ++i) {
            free_document(collection->documents + i);
        }
        free(collection->documents);
        vdb_embedding_close(collection->model);
        free(collection->path);
        free(collection);
    }
}

static bool collect_chunk(void *context, size_t begin, size_t end, const float *vector)
{
    Document *document = context;
    if (document->count == document->capacity) {
        Chunk *grown = grow_array(document->chunks, &document->capacity, sizeof(Chunk));
        if (grown == NULL) {
            return false;
        }
        document->chunks = grown;
    }
    Chunk *chunk = document->chunks + document->count++;
    chunk->begin = begin;
    chunk->end = end;
    memcpy(chunk->vector, vector, sizeof(chunk->vector));
    return true;
}

static void encode_chunk(const Chunk *chunk, unsigned char *bytes)
{
    vdb_pack_le(bytes, 8, chunk->begin);
    vdb_pack_le(bytes + 8, 8, chunk->end);
    for (size_t i = 0; i < VDB_TEXT_DIMENSIONS; ++i) {
        uint32_t bits;
        memcpy(&bits, chunk->vector + i, sizeof(bits));
        vdb_pack_le(bytes + 16 + i * 4, 4, bits);
    }
}

static VdbStatus append_frame(VdbCollection *collection, VdbFile file, int64_t length,
                                  const Document *document, size_t text)
{
    size_t payload;
    if (!payload_bytes(text, document->count, &payload) ||
        (uint64_t)(INT64_MAX - collection->end) < FRAME_BYTES + payload + CHECKSUM_BYTES) {
        return VDB_WRITE_FAILED;
    }
    size_t size = FRAME_BYTES + payload + CHECKSUM_BYTES;
    unsigned char *frame = malloc(size);
    if (frame == NULL) {
        return VDB_ALLOCATION_FAILED;
    }
    vdb_pack_le(frame, 8, document->id);
    vdb_pack_le(frame + 8, 8, text);
    vdb_pack_le(frame + 16, 8, document->count);
    vdb_pack_le(frame + 24, 8, document->tag);
    vdb_pack_le(frame + 32, 8, digest(frame, 32));
    unsigned char *body = frame + FRAME_BYTES;
    if (text != 0) {
        memcpy(body, document->text, text);
    }
    for (size_t i = 0; i < document->count; ++i) {
        encode_chunk(document->chunks + i, body + text + i * CHUNK_BYTES);
    }
    vdb_pack_le(body + payload, CHECKSUM_BYTES, digest(body, payload));
    bool ok = (length == collection->end || vdb_file_truncate(file, collection->end)) &&
              vdb_file_write_at(file, frame, size, collection->end) && vdb_file_sync(file);
    free(frame);
    if (!ok) {
        return VDB_WRITE_FAILED;
    }
    collection->end += (int64_t)size;
    return VDB_OK;
}

static VdbStatus mutate(VdbCollection *collection, Document *document, size_t text)
{
    vdb_sdk_lock_files();
    VdbFile file = open_locked(collection, true);
    VdbStatus status = VDB_OPEN_FAILED;
    if (file != VDB_FILE_INVALID) {
        int64_t length;
        status = catch_up(collection, file, &length);
        if (status == VDB_OK) {
            size_t row = find_document(collection, document->id);
            if (text != 0 || exists(collection, row, document->id)) {
                status = reserve_document(collection, row, document)
                         ? append_frame(collection, file, length, document, text)
                         : VDB_ALLOCATION_FAILED;
                if (status == VDB_OK) {
                    apply_document(collection, row, document);
                }
            }
        }
        vdb_file_close(file);
    }
    vdb_sdk_unlock_files();
    return status;
}

VdbStatus vdb_collection_upsert(VdbCollection *collection, uint64_t id, uint32_t tag, const char *text)
{
    if (collection == NULL || text == NULL) {
        return VDB_INVALID_ARGUMENT;
    }
    Document document = {.id = id, .tag = tag};
    VdbEmbedStatus embedded = vdb_embed_chunks(collection->model, text, collection->chunk_tokens,
                                               collect_chunk, &document);
    VdbStatus status = VDB_TEXT_FAILED;
    if (embedded == VDB_EMBED_OK && document.count != 0) {
        size_t length = strlen(text) + 1;
        document.text = malloc(length);
        if (document.text != NULL) {
            memcpy(document.text, text, length);
            status = mutate(collection, &document, length);
        } else {
            status = VDB_ALLOCATION_FAILED;
        }
    } else if (embedded == VDB_EMBED_SINK_FAILED || embedded == VDB_EMBED_NO_MEMORY) {
        status = VDB_ALLOCATION_FAILED;
    }
    free_document(&document);
    return status;
}

VdbStatus vdb_collection_delete(VdbCollection *collection, uint64_t id)
{
    Document document = {.id = id};
    return collection == NULL ? VDB_INVALID_ARGUMENT : mutate(collection, &document, 0);
}

typedef struct {
    const Document *document;
    const Chunk *chunk;
    double distance;
} Candidate;

static Candidate best_passage(const Document *document, const float *query)
{
    Candidate best = {.document = document, .distance = INFINITY};
    for (size_t i = 0; i < document->count; ++i) {
        const Chunk *chunk = document->chunks + i;
        double distance = vdb_distance(query, chunk->vector, VDB_TEXT_DIMENSIONS);
        if (distance < best.distance) {
            best.distance = distance;
            best.chunk = chunk;
        }
    }
    return best;
}

static void rank_candidate(Candidate *ranked, size_t *count, size_t k, Candidate candidate)
{
    /* Documents are traversed in ID order. Insert after equal distances. */
    size_t position = *count;
    while (position > 0 && candidate.distance < ranked[position - 1].distance) {
        --position;
    }
    if (position < k) {
        *count += (size_t)(*count < k);
        if (position + 1 < *count) {
            memmove(ranked + position + 1, ranked + position, (*count - position - 1) * sizeof(*ranked));
        }
        ranked[position] = candidate;
    }
}

void vdb_collection_results_free(VdbDocumentResult *results, size_t count)
{
    if (results != NULL) {
        for (size_t i = 0; i < count; ++i) {
            free((void *)results[i].passage);
        }
        free(results);
    }
}

static VdbStatus copy_results(const Candidate *ranked, size_t count, VdbDocumentResult **out)
{
    VdbDocumentResult *results = count == 0 ? NULL : calloc(count, sizeof(*results));
    if (count != 0 && results == NULL) {
        return VDB_ALLOCATION_FAILED;
    }
    for (size_t i = 0; i < count; ++i) {
        const Candidate *hit = ranked + i;
        size_t begin = hit->chunk->begin, end = hit->chunk->end;
        char *passage = malloc(end - begin + 1);
        if (passage == NULL) {
            vdb_collection_results_free(results, i);
            return VDB_ALLOCATION_FAILED;
        }
        memcpy(passage, hit->document->text + begin, end - begin);
        passage[end - begin] = '\0';
        results[i] = (VdbDocumentResult){.id = hit->document->id, .tag = hit->document->tag,
                                         .squared_distance = hit->distance, .byte_start = begin,
                                         .byte_end = end, .passage = passage};
    }
    *out = results;
    return VDB_OK;
}

VdbStatus vdb_collection_search(VdbCollection *collection, const char *query, size_t k,
                                const uint32_t *tag, VdbDocumentResult **out, size_t *count)
{
    if (out == NULL || count == NULL) {
        return VDB_INVALID_ARGUMENT;
    }
    *out = NULL;
    *count = 0;
    if (collection == NULL || query == NULL || k == 0) {
        return VDB_INVALID_ARGUMENT;
    }
    float vector[VDB_TEXT_DIMENSIONS];
    VdbEmbedStatus embedded = vdb_embed_text(collection->model, query, vector);
    if (embedded != VDB_EMBED_OK) {
        return embedded == VDB_EMBED_NO_MEMORY ? VDB_ALLOCATION_FAILED : VDB_TEXT_FAILED;
    }
    VdbStatus status = refresh(collection);
    if (status != VDB_OK || collection->count == 0) {
        return status;
    }
    k = k < collection->count ? k : collection->count;
    if (k > SIZE_MAX / sizeof(Candidate) || k > SIZE_MAX / sizeof(VdbDocumentResult)) {
        return VDB_ALLOCATION_FAILED;
    }
    Candidate *ranked = malloc(k * sizeof(*ranked));
    if (ranked == NULL) {
        return VDB_ALLOCATION_FAILED;
    }
    size_t found = 0;
    for (size_t i = 0; i < collection->count; ++i) {
        const Document *document = collection->documents + i;
        if (tag == NULL || document->tag == *tag) {
            rank_candidate(ranked, &found, k, best_passage(document, vector));
        }
    }
    status = copy_results(ranked, found, out);
    free(ranked);
    if (status == VDB_OK) {
        *count = found;
    }
    return status;
}
