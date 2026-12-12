#include "encoding.h"
#include "hnsw_internal.h"
#include "store_file.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { CACHE_HEADER_SIZE = 36, CACHE_BUFFER_SIZE = 16384 };
/* Bump the format byte when either graph construction or log fingerprinting changes. */
static const unsigned char CACHE_MAGIC[8] = {'V', 'D', 'B', 'G', 'R', 'A', 'F', 2};

typedef struct {
    VdbFile file;
    int64_t offset;
    int64_t end;
    uint64_t digest;
    size_t position;
    size_t length;
    unsigned char buffer[CACHE_BUFFER_SIZE];
} CacheReader;

static void cache_header(unsigned char header[CACHE_HEADER_SIZE], const VdbStore *snapshot)
{
    const VdbData *data = vdb_store_data(snapshot);
    memcpy(header, CACHE_MAGIC, sizeof(CACHE_MAGIC));
    vdb_pack_le(header + 8, 4, data->dimensions);
    vdb_pack_le(header + 12, 4, data->count);
    vdb_pack_le(header + 16, 8, vdb_store_fingerprint(snapshot));
    vdb_pack_le(header + 24, 4, M);
    vdb_pack_le(header + 28, 4, EF_CONSTRUCTION);
    vdb_pack_le(header + 32, 4, MAX_LAYER);
}

static bool read_bytes(CacheReader *reader, unsigned char *out, size_t count)
{
    while (count != 0) {
        if (reader->position == reader->length) {
            int64_t remaining = reader->end - reader->offset;
            if (remaining == 0) {
                return false;
            }
            reader->length = remaining < CACHE_BUFFER_SIZE ? (size_t)remaining : CACHE_BUFFER_SIZE;
            reader->position = 0;
            if (!vdb_file_read_at(reader->file, reader->buffer, reader->length, reader->offset)) {
                return false;
            }
            reader->offset += (int64_t)reader->length;
            reader->digest = vdb_digest(reader->digest, reader->buffer, reader->length);
        }
        size_t available = reader->length - reader->position;
        size_t take = count < available ? count : available;
        memcpy(out, reader->buffer + reader->position, take);
        reader->position += take;
        out += take;
        count -= take;
    }
    return true;
}

static bool read_links(CacheReader *reader, VdbGraph *graph)
{
    size_t count = graph->data->count;
    for (size_t row = 0; row < count; ++row) {
        unsigned top = graph->nodes[row].level;
        if (top > graph->top) {
            graph->top = top;
            graph->entry = row;
        }
        for (unsigned level = 0; level <= top; ++level) {
            unsigned char degree;
            unsigned char encoded[4 * BASE_DEGREE];
            if (!read_bytes(reader, &degree, 1) || degree > (level == 0 ? BASE_DEGREE : M) ||
                !read_bytes(reader, encoded, (size_t)degree * 4)) {
                return false;
            }
            size_t *links = neighbors_at(graph, row, level);
            for (size_t i = 0; i < degree; ++i) {
                uint64_t neighbor = vdb_unpack_le(encoded + i * 4, 4);
                if (neighbor >= count || neighbor == row || graph->nodes[neighbor].level < level) {
                    return false;
                }
                for (size_t previous = 0; previous < i; ++previous) {
                    if (links[previous] == neighbor) {
                        return false;
                    }
                }
                links[i] = (size_t)neighbor;
            }
            graph->nodes[row].degrees[level] = degree;
        }
    }
    return reader->position == reader->length && reader->offset == reader->end;
}

static bool matches_legacy_header(const VdbStore *snapshot, const char *path,
                                  const unsigned char *stored, const unsigned char *header)
{
    unsigned char legacy[CACHE_HEADER_SIZE];
    memcpy(legacy, header, sizeof(legacy));
    legacy[7] = 1;
    memcpy(legacy + 16, stored + 16, 8);
    return memcmp(stored, legacy, sizeof(legacy)) == 0 &&
           vdb_store_matches_legacy(snapshot, path, vdb_unpack_le(stored + 16, 8));
}

static VdbGraph *load_graph(VdbFile file, const VdbStore *snapshot, const char *path,
                            const unsigned char header[CACHE_HEADER_SIZE], bool *legacy)
{
    const VdbData *data = vdb_store_data(snapshot);
    unsigned char stored_header[CACHE_HEADER_SIZE];
    unsigned char footer[8];
    int64_t length;
    bool regular;
    if (!vdb_file_info(file, &length, &regular) || !regular ||
        length < CACHE_HEADER_SIZE + (int64_t)sizeof(footer) + (int64_t)data->count ||
        !vdb_file_read_at(file, stored_header, sizeof(stored_header), 0) ||
        !vdb_file_read_at(file, footer, sizeof(footer), length - (int64_t)sizeof(footer))) {
        return NULL;
    }
    *legacy = memcmp(stored_header, header, sizeof(stored_header)) != 0;
    if (*legacy && !matches_legacy_header(snapshot, path, stored_header, header)) {
        return NULL;
    }

    CacheReader reader = {
        .file = file, .offset = CACHE_HEADER_SIZE, .end = length - (int64_t)sizeof(footer),
        .digest = vdb_digest(VDB_FNV_OFFSET, stored_header, sizeof(stored_header)),
    };
    VdbGraph *graph = vdb_graph_allocate(data);
    if (graph != NULL &&
        (!read_links(&reader, graph) || reader.digest != vdb_unpack_le(footer, sizeof(footer)))) {
        vdb_graph_free(graph);
        return NULL;
    }
    return graph;
}

static bool write_block(VdbFile file, const unsigned char *bytes, size_t length,
                        int64_t *offset, uint64_t *digest)
{
    if (!vdb_file_write_at(file, bytes, length, *offset)) {
        return false;
    }
    *offset += (int64_t)length;
    *digest = vdb_digest(*digest, bytes, length);
    return true;
}

static bool write_graph(VdbFile file, const VdbGraph *graph,
                        const unsigned char header[CACHE_HEADER_SIZE])
{
    uint64_t digest = VDB_FNV_OFFSET;
    int64_t offset = 0;
    if (!write_block(file, header, CACHE_HEADER_SIZE, &offset, &digest)) {
        return false;
    }
    unsigned char bytes[CACHE_BUFFER_SIZE];
    size_t used = 0;
    for (size_t row = 0; row < graph->data->count; ++row) {
        for (unsigned level = 0; level <= graph->nodes[row].level; ++level) {
            unsigned char degree = graph->nodes[row].degrees[level];
            if (sizeof(bytes) - used < 1 + (size_t)degree * 4) {
                if (!write_block(file, bytes, used, &offset, &digest)) {
                    return false;
                }
                used = 0;
            }
            bytes[used++] = degree;
            const size_t *links = neighbors_at(graph, row, level);
            for (size_t i = 0; i < degree; ++i) {
                vdb_pack_le(bytes + used, 4, links[i]);
                used += 4;
            }
        }
    }
    if (!write_block(file, bytes, used, &offset, &digest)) {
        return false;
    }
    unsigned char footer[8];
    vdb_pack_le(footer, sizeof(footer), digest);
    return vdb_file_write_at(file, footer, sizeof(footer), offset);
}

static char *append_suffix(const char *path, const char *suffix)
{
    size_t length = strlen(path);
    size_t suffix_size = strlen(suffix) + 1;
    if (length > SIZE_MAX - suffix_size) {
        return NULL;
    }
    char *result = malloc(length + suffix_size);
    if (result != NULL) {
        memcpy(result, path, length);
        memcpy(result + length, suffix, suffix_size);
    }
    return result;
}

static bool save_graph(const char *path, const char *cache_path, const VdbStore *snapshot,
                       const VdbGraph *graph, const unsigned char header[CACHE_HEADER_SIZE])
{
    char *temporary = append_suffix(cache_path, ".tmp.XXXXXX");
    if (temporary == NULL) {
        return false;
    }
    VdbFile file = vdb_file_temporary(temporary);
    bool saved = false;
    if (file != VDB_FILE_INVALID) {
        bool written = write_graph(file, graph, header) && vdb_file_sync(file);
        bool closed = vdb_file_close(file);
        saved = written && closed && vdb_store_publish_cache(snapshot, path, temporary, cache_path);
        if (!saved) {
            vdb_file_remove_temp(temporary);
        }
    }
    free(temporary);
    return saved;
}

VdbGraph *vdb_graph_cached(const VdbStore *snapshot, const char *path, bool explain)
{
    const VdbData *data = vdb_store_data(snapshot);
    char *cache_path = data->count != 0 && (uintmax_t)data->count <= UINT32_MAX
        ? append_suffix(path, ".hnsw") : NULL;
    if (cache_path == NULL) {
        if (explain) {
            fputs("graph_cache=unavailable\n", stderr);
        }
        return vdb_graph_build(data);
    }

    unsigned char header[CACHE_HEADER_SIZE];
    cache_header(header, snapshot);
    VdbFile file = vdb_file_open(cache_path, false);
    VdbGraph *graph = NULL;
    bool legacy = false;
    if (file != VDB_FILE_INVALID) {
        graph = load_graph(file, snapshot, path, header, &legacy);
        vdb_file_close(file);
    }
    if (graph != NULL) {
        if (legacy) {
            bool saved = save_graph(path, cache_path, snapshot, graph, header);
            if (explain) {
                fprintf(stderr, "graph_cache=legacy_hit saved=%s\n", saved ? "yes" : "no");
            }
        } else if (explain) {
            fputs("graph_cache=hit\n", stderr);
        }
    } else {
        graph = vdb_graph_build(data);
        bool saved = graph != NULL && save_graph(path, cache_path, snapshot, graph, header);
        if (explain) {
            fprintf(stderr, "graph_cache=miss saved=%s\n", saved ? "yes" : "no");
        }
    }
    free(cache_path);
    return graph;
}
