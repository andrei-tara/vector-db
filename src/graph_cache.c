#include "encoding.h"
#include "hnsw_internal.h"
#include "log_hash.h"
#include "platform.h"
#include "store_file.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { CACHE_HEADER_SIZE = 36, CACHE_BUFFER_SIZE = 16384 };
_Static_assert(CACHE_BUFFER_SIZE >= 4 * BASE_DEGREE,
               "The cache buffer must hold a full adjacency list.");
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

/* The returned view is valid until the next read. Retain only a split field
 * when refilling so ordinary fields can be decoded directly in the buffer. */
static const unsigned char *read_bytes(CacheReader *reader, size_t count)
{
    size_t available = reader->length - reader->position;
    if (count > available) {
        int64_t remaining = reader->end - reader->offset;
        if (remaining < (int64_t)(count - available)) {
            return NULL;
        }
        size_t capacity = sizeof(reader->buffer) - available;
        size_t refill = remaining < (int64_t)capacity ? (size_t)remaining : capacity;
        if (available != 0) {
            memmove(reader->buffer, reader->buffer + reader->position, available);
        }
        if (!vdb_file_read_at(reader->file, reader->buffer + available, refill, reader->offset)) {
            return NULL;
        }
        reader->offset += (int64_t)refill;
        reader->digest = vdb_digest(reader->digest, reader->buffer + available, refill);
        reader->position = 0;
        reader->length = available + refill;
    }
    const unsigned char *bytes = reader->buffer + reader->position;
    reader->position += count;
    return bytes;
}

static bool read_links(CacheReader *reader, VdbGraph *graph, unsigned char *seen, size_t count)
{
    for (size_t row = 0; row < count; ++row) {
        unsigned top = graph->nodes[row].level;
        if (top > graph->top) {
            graph->top = top;
            graph->entry = row;
        }
        for (unsigned level = 0; level <= top; ++level) {
            const unsigned char *degree_bytes = read_bytes(reader, 1);
            if (degree_bytes == NULL || *degree_bytes > (level == 0 ? BASE_DEGREE : M)) {
                return false;
            }
            unsigned char degree = *degree_bytes;
            const unsigned char *encoded = read_bytes(reader, (size_t)degree * 4);
            if (encoded == NULL) {
                return false;
            }
            uint32_t *links = neighbors_at(graph, row, level, false).words;
            for (size_t i = 0; i < degree; ++i) {
                uint32_t neighbor = (uint32_t)vdb_unpack_le(encoded + i * 4, 4);
                if (neighbor >= count || neighbor == row || graph->nodes[neighbor].level < level) {
                    return false;
                }
                unsigned char bit = (unsigned char)(1U << (neighbor % 8));
                if ((seen[neighbor / 8] & bit) != 0) {
                    return false;
                }
                seen[neighbor / 8] |= bit;
                links[i] = neighbor;
            }
            /* Only this list owns marks. Clear its touched bytes for reuse. */
            for (size_t i = 0; i < degree; ++i) {
                seen[links[i] / 8] = 0;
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
                            const unsigned char header[CACHE_HEADER_SIZE], bool *legacy, size_t *extended)
{
    const VdbData *data = vdb_store_data(snapshot);
    unsigned char stored_header[CACHE_HEADER_SIZE];
    unsigned char footer[8];
    int64_t length;
    bool regular;
    if (!vdb_file_info(file, &length, &regular) || !regular ||
        length < CACHE_HEADER_SIZE + (int64_t)sizeof(footer) ||
        !vdb_file_read_at(file, stored_header, sizeof(stored_header), 0) ||
        !vdb_file_read_at(file, footer, sizeof(footer), length - (int64_t)sizeof(footer))) {
        return NULL;
    }
    size_t rows = (size_t)vdb_unpack_le(stored_header + 12, 4);
    if (!rows || rows > data->count ||
        length < CACHE_HEADER_SIZE + (int64_t)sizeof(footer) + (int64_t)rows) return NULL;
    if (rows < data->count) {
        /* Only the canonical graph uses insertion order. Bound all decoded
         * neighbors to the old count, even though storage fits the new rows. */
        if (memcmp(stored_header, header, 12) != 0 ||
            memcmp(stored_header + 24, header + 24, CACHE_HEADER_SIZE - 24) != 0 ||
            !vdb_store_matches_prefix(snapshot, path, rows, vdb_unpack_le(stored_header + 16, 8))) {
            return NULL;
        }
    } else {
        *legacy = memcmp(stored_header, header, sizeof(stored_header)) != 0;
        if (*legacy && !matches_legacy_header(snapshot, path, stored_header, header)) return NULL;
    }

    CacheReader reader = {
        .file = file, .offset = CACHE_HEADER_SIZE, .end = length - (int64_t)sizeof(footer),
        .digest = vdb_digest(VDB_FNV_OFFSET, stored_header, sizeof(stored_header)),
    };
    VdbGraph *graph = vdb_graph_allocate(data);
    if (graph == NULL) {
        return NULL;
    }
    size_t seen_bytes = data->count / 8 + (data->count % 8 != 0);
    unsigned char *seen = calloc(seen_bytes, sizeof(*seen));
    bool valid = seen != NULL && read_links(&reader, graph, seen, rows) &&
                 reader.digest == vdb_unpack_le(footer, sizeof(footer));
    free(seen);
    if (!valid || !vdb_graph_extend(graph, rows)) {
        vdb_graph_free(graph);
        return NULL;
    }
    *extended = data->count - rows;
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
            const uint32_t *links = neighbors_at(graph, row, level, false).words;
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

/* A live layout may be in breadth-first order. Map its IDs back to the
 * validated log prefix before inserting the tail. Copy only live edges:
 * the old graph may be mmap-backed or pinned by other readers. */
static uint32_t *canonical_rows(const VdbData *data, const VdbData *old)
{
    size_t n = old->count;
    if (n > SIZE_MAX / 4 / sizeof(uint32_t)) return NULL;
    size_t slots = 1;
    while (slots < 2 * n) slots *= 2;
    uint32_t *table = calloc(slots, sizeof(*table));
    uint32_t *order = malloc(n * sizeof(*order));
    if (!table || !order) { free(table); free(order); return NULL; }
    for (size_t i = 0; i < n; ++i) {
        uint64_t id = data->ids[i];
        size_t p = ((id ^ (id >> 32)) * UINT64_C(11400714819323198485)) & (slots - 1);
        while (table[p]) {
            if (data->ids[table[p] - 1] == id) goto invalid;
            p = (p + 1) & (slots - 1);
        }
        table[p] = (uint32_t)i + 1;
    }
    for (size_t i = 0; i < n; ++i) {
        uint64_t id = old->ids[i];
        size_t p = ((id ^ (id >> 32)) * UINT64_C(11400714819323198485)) & (slots - 1);
        while (table[p] && data->ids[table[p] - 1] != id) p = (p + 1) & (slots - 1);
        if (!table[p]) goto invalid;
        order[i] = table[p] - 1;
    }
    free(table);
    return order;
invalid:
    free(table);
    free(order);
    return NULL;
}

VdbGraph *vdb_graph_from_prefix(const VdbStore *snapshot, const char *path,
                               const VdbStore *previous, const VdbGraph *old, bool reordered)
{
    const VdbData *data = vdb_store_data(snapshot);
    size_t n = old->data->count;
    if (!n || n >= data->count || wide_neighbors(data->count) ||
        old->data->dimensions != data->dimensions ||
        !vdb_store_matches_prefix(snapshot, path, n, vdb_store_fingerprint(previous))) return NULL;
    uint32_t *order = reordered ? canonical_rows(data, old->data) : NULL;
    if (reordered && !order) return NULL;
    VdbGraph *g = vdb_graph_allocate(data);
    if (!g) { free(order); return NULL; }
    g->entry = order ? order[old->entry] : old->entry;
    g->top = old->top;
    for (size_t i = 0; i < n; ++i) {
        size_t dst = order ? order[i] : i;
        const Node *node = old->nodes + i;
        if (node->level != g->nodes[dst].level) {
            free(order);
            vdb_graph_free(g);
            return NULL;
        }
        for (unsigned level = 0; level <= node->level; ++level) {
            size_t degree = node->degrees[level];
            g->nodes[dst].degrees[level] = node->degrees[level];
            uint32_t *out = neighbors_at(g, dst, level, false).words;
            const uint32_t *in = neighbors_at(old, i, level, false).words;
            for (size_t j = 0; j < degree; ++j) out[j] = order ? order[in[j]] : in[j];
        }
    }
    free(order);
    if (vdb_graph_extend(g, n)) return g;
    vdb_graph_free(g);
    return NULL;
}

VdbGraph *vdb_graph_cached(const VdbStore *snapshot, const char *path, bool explain)
{
    const VdbData *data = vdb_store_data(snapshot);
    /* The cache header and adjacency fields both use 32-bit integers. */
    char *cache_path = data->count != 0 && !wide_neighbors(data->count)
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
    size_t extended = 0;
    if (file != VDB_FILE_INVALID) {
        graph = load_graph(file, snapshot, path, header, &legacy, &extended);
        vdb_file_close(file);
    }
    if (graph != NULL) {
        if (legacy || extended) {
            bool saved = save_graph(path, cache_path, snapshot, graph, header);
            if (explain && extended) {
                fprintf(stderr, "graph_cache=miss saved=%s extended=%zu\n", saved ? "yes" : "no", extended);
            } else if (explain) {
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

/* The layout cache stores fixed-width little-endian arrays. The format
 * version also identifies the row permutation and the Node encoding. */
/* v2 puts vectors immediately after a zero-padded header. With a page-aligned
 * mapping, rows whose width is a multiple of 128 bytes (including 96 floats)
 * no longer straddle an extra cache line. Older caches are rebuilt on miss. */
enum { LAYOUT_HEADER_SIZE = 128, LAYOUT_BLOCK = 4 * 1024 * 1024 };
static const unsigned char LAYOUT_MAGIC[8] = {'V', 'D', 'B', 'L', 'A', 'Y', 'T', 2};
_Static_assert(sizeof(Node) == 32 && offsetof(Node, level) == 8 &&
               offsetof(Node, degrees) == 9 && offsetof(Node, reserved) == 26,
               "The layout cache requires fixed-width nodes.");

static bool layout_supported(void)
{
    const uint16_t one = 1;
    return *(const unsigned char *)&one == 1;
}

static bool layout_sizes(uint32_t dimensions, uint32_t count, uint64_t upper,
                         size_t sizes[6], int64_t *length)
{
    if (dimensions == 0 || dimensions > VDB_MAX_DIMENSIONS || count == 0 ||
        upper > (uint64_t)count * MAX_LAYER * M) {
        return false;
    }
    const uint64_t widths[] = {
        (uint64_t)count * sizeof(uint64_t), (uint64_t)count * sizeof(uint32_t),
        (uint64_t)count * dimensions * sizeof(float), (uint64_t)count * sizeof(Node),
        (uint64_t)count * BASE_DEGREE * sizeof(uint32_t), upper * sizeof(uint32_t),
    };
    *length = LAYOUT_HEADER_SIZE + 8;
    for (size_t i = 0; i < sizeof(widths) / sizeof(widths[0]); ++i) {
        if (widths[i] > SIZE_MAX) {
            return false;
        }
        sizes[i] = (size_t)widths[i];
        *length += (int64_t)widths[i];
    }
    return true;
}

static bool layout_payload(VdbFile file, const unsigned char header[LAYOUT_HEADER_SIZE],
                           const VdbGraph *graph, const size_t sizes[6], bool write)
{
    const VdbData *data = graph->data;
    void *sections[] = {data->ids, data->tags, data->vectors, graph->nodes,
                        graph->base_links, graph->upper_links};
    VdbLogHash hash = vdb_log_hash_start();
    vdb_log_hash_update(&hash, header, LAYOUT_HEADER_SIZE);
    int64_t offset = LAYOUT_HEADER_SIZE;
    /* Keep the size table in logical order, but serialize vectors first. */
    static const unsigned char order[] = {2, 0, 1, 3, 4, 5};
    for (size_t section = 0; section < sizeof(order); ++section) {
        size_t i = order[section];
        unsigned char *bytes = sections[i];
        for (size_t done = 0; done < sizes[i];) {
            size_t block = sizes[i] - done < LAYOUT_BLOCK ? sizes[i] - done : LAYOUT_BLOCK;
            bool ok = write ? vdb_file_write_at(file, bytes + done, block, offset)
                            : vdb_file_read_at(file, bytes + done, block, offset);
            if (!ok) {
                return false;
            }
            vdb_log_hash_update(&hash, bytes + done, block);
            done += block;
            offset += (int64_t)block;
        }
    }
    unsigned char footer[8];
    if (write) {
        vdb_pack_le(footer, sizeof(footer), vdb_log_hash_value(&hash));
        return vdb_file_write_at(file, footer, sizeof(footer), offset);
    }
    return vdb_file_read_at(file, footer, sizeof(footer), offset) &&
           vdb_unpack_le(footer, sizeof(footer)) == vdb_log_hash_value(&hash);
}

static bool layout_graph_valid(const VdbGraph *graph, uint64_t upper)
{
    size_t count = graph->data->count;
    if (graph->nodes[graph->entry].level != graph->top) {
        return false;
    }
    /* Reduce the compact base IDs, including the initialized spare slots,
     * so the compiler can check several IDs at once. */
    uint32_t largest = 0;
    for (size_t i = 0; i < count * BASE_DEGREE; ++i) {
        uint32_t row = graph->base_links[i];
        largest = row > largest ? row : largest;
    }
    if (largest >= count) {
        return false;
    }
    for (size_t row = 0; row < count; ++row) {
        const Node *node = &graph->nodes[row];
        if (node->level > graph->top || node->degrees[0] > BASE_DEGREE ||
            node->upper_offset > upper || (uint64_t)node->level * M > upper - node->upper_offset) {
            return false;
        }
        for (unsigned level = 1; level <= node->level; ++level) {
            unsigned degree = node->degrees[level];
            if (degree > M) {
                return false;
            }
            const uint32_t *links = neighbors_at(graph, row, level, false).words;
            for (size_t i = 0; i < degree; ++i) {
                if (links[i] >= count || graph->nodes[links[i]].level < level) {
                    return false;
                }
            }
        }
    }
    return true;
}

typedef struct {
    VdbFile file;
    const unsigned char *header;
    VdbGraph *graph;
    const size_t *sizes;
    uint64_t upper;
    const unsigned char *view;
    size_t view_length;
} LayoutRead;

static bool restore_mapped_payload(const LayoutRead *read)
{
    size_t body = read->view_length - 8;
    size_t capacity = body < LAYOUT_BLOCK ? body : LAYOUT_BLOCK;
    unsigned char *buffer = malloc(capacity);
    if (buffer == NULL) {
        return false;
    }
    VdbLogHash hash = vdb_log_hash_start();
    /* Read ahead in bounded chunks, then hash each range in the view while
     * its pages are warm in the file cache. */
    for (size_t offset = 0; offset < body;) {
        size_t block = body - offset < capacity ? body - offset : capacity;
        if (!vdb_file_read_at(read->file, buffer, block, (int64_t)offset)) {
            free(buffer);
            return false;
        }
        vdb_log_hash_update(&hash, read->view + offset, block);
        offset += block;
    }
    free(buffer);
    if (vdb_log_hash_value(&hash) != vdb_unpack_le(read->view + body, 8) ||
        memcmp(read->view, read->header, LAYOUT_HEADER_SIZE) != 0) {
        return false;
    }
    /* A variable row width or count can leave 64-bit arrays unaligned. */
    const unsigned char *ids = read->view + LAYOUT_HEADER_SIZE + read->sizes[2];
    const unsigned char *nodes = ids + read->sizes[0] + read->sizes[1];
    if ((const void *)read->graph->data->ids != ids)
        memcpy(read->graph->data->ids, ids, read->sizes[0]);
    if (!read->graph->mapped_nodes) memcpy(read->graph->nodes, nodes, read->sizes[3]);
    return true;
}

static bool restore_layout_payload(void *arg)
{
    const LayoutRead *read = arg;
    bool valid = read->view != NULL ? restore_mapped_payload(read)
        : layout_payload(read->file, read->header, read->graph, read->sizes, false);
    return valid && layout_graph_valid(read->graph, read->upper);
}

static bool validate_layout_log(void *arg)
{
    return vdb_store_validate_layout(arg);
}

static unsigned char *map_layout(VdbFile file, int64_t length, const size_t sizes[6],
                                 VdbStore *store, VdbGraph *graph)
{
    /* These sections start at four-byte boundaries in the layout file. */
    if ((uint64_t)length > SIZE_MAX || _Alignof(float) > 4 || _Alignof(uint32_t) > 4) {
        return NULL;
    }
    unsigned char *view = vdb_file_map_read(file, (size_t)length);
    if (view != NULL) {
        unsigned char *vectors = view + LAYOUT_HEADER_SIZE;
        unsigned char *tags = vectors + sizes[2] + sizes[0];
        unsigned char *base = tags + sizes[1] + sizes[3];
        /* Map aligned sections directly so the OS can reclaim their clean
         * pages along with the vectors. Odd counts can require owned copies. */
        unsigned char *ids = vectors + sizes[2];
        unsigned char *nodes = tags + sizes[1];
        uint64_t *mapped_ids = (uintptr_t)ids % _Alignof(uint64_t) ? NULL : (void *)ids;
        VdbData *data = vdb_store_adopt_layout_map(store, view, (size_t)length, mapped_ids);
        if ((uintptr_t)nodes % _Alignof(Node) == 0) {
            free(graph->nodes);
            graph->nodes = (void *)nodes;
            graph->mapped_nodes = true;
        }
        free(graph->base_links);
        free(graph->upper_links);
        data->tags = (void *)tags;
        data->vectors = (void *)vectors;
        graph->base_links = (void *)base;
        graph->upper_links = sizes[5] == 0 ? NULL : (void *)(base + sizes[4]);
        graph->mapped_links = true;
    }
    return view;
}

static VdbGraph *read_layout(VdbFile file, const char *path, VdbStore **snapshot)
{
    unsigned char header[LAYOUT_HEADER_SIZE];
    int64_t actual;
    bool regular;
    if (!vdb_file_info(file, &actual, &regular) || !regular || actual < LAYOUT_HEADER_SIZE + 8 ||
        !vdb_file_read_at(file, header, sizeof(header), 0) ||
        memcmp(header, LAYOUT_MAGIC, sizeof(LAYOUT_MAGIC)) != 0 ||
        vdb_unpack_le(header + 24, 4) != M || vdb_unpack_le(header + 28, 4) != EF_CONSTRUCTION ||
        vdb_unpack_le(header + 32, 4) != MAX_LAYER) {
        return NULL;
    }
    uint32_t dimensions = (uint32_t)vdb_unpack_le(header + 8, 4);
    uint32_t count = (uint32_t)vdb_unpack_le(header + 12, 4);
    uint32_t entry = (uint32_t)vdb_unpack_le(header + 36, 4);
    uint32_t top = (uint32_t)vdb_unpack_le(header + 40, 4);
    uint64_t upper = vdb_unpack_le(header + 44, 8);
    size_t sizes[6];
    int64_t expected;
    if (entry >= count || top > MAX_LAYER || !layout_sizes(dimensions, count, upper, sizes, &expected) ||
        actual != expected) {
        return NULL;
    }
    VdbData *data;
    VdbStore *store = vdb_store_prepare_layout(path, dimensions, count, vdb_unpack_le(header + 16, 8), &data);
    if (store == NULL) {
        return NULL;
    }
    VdbGraph *graph = calloc(1, sizeof(*graph));
    if (graph != NULL) {
        graph->data = data;
        graph->entry = entry;
        graph->top = top;
        unsigned char *view = map_layout(file, expected, sizes, store, graph);
        if (!graph->mapped_nodes) graph->nodes = malloc(sizes[3]);
        if (view != NULL) {
            if (!data->ids) data->ids = malloc(sizes[0]);
        } else if (vdb_store_allocate_layout(store)) {
            graph->base_links = malloc(sizes[4]);
            graph->upper_links = upper == 0 ? NULL : malloc(sizes[5]);
        }
        LayoutRead read = {.file = file, .header = header, .graph = graph, .sizes = sizes, .upper = upper,
                           .view = view, .view_length = view == NULL ? 0 : (size_t)expected};
        if (data->ids != NULL && graph->nodes != NULL && graph->base_links != NULL &&
            (upper == 0 || graph->upper_links != NULL) &&
            vdb_run_parallel(validate_layout_log, store, restore_layout_payload, &read)) {
            *snapshot = store;
            return graph;
        }
    }
    vdb_graph_free(graph);
    vdb_store_close(store);
    return NULL;
}

VdbGraph *vdb_graph_load_layout(const char *path, VdbStore **snapshot)
{
    char *cache = layout_supported() ? append_suffix(path, ".hnsw.layout") : NULL;
    if (cache == NULL) {
        return NULL;
    }
    VdbFile file = vdb_file_open(cache, false);
    free(cache);
    if (file == VDB_FILE_INVALID) {
        return NULL;
    }
    VdbGraph *graph = read_layout(file, path, snapshot);
    vdb_file_close(file);
    return graph;
}

bool vdb_graph_save_layout(const char *path, VdbStore *snapshot, VdbGraph *graph)
{
    const VdbData *data = vdb_store_data(snapshot);
    if (!layout_supported() || data != graph->data || data->count == 0 || wide_neighbors(data->count)) {
        return false;
    }
    uint64_t upper = 0;
    for (size_t row = 0; row < data->count; ++row) {
        upper += (uint64_t)graph->nodes[row].level * M;
    }
    size_t sizes[6];
    int64_t length;
    if (!layout_sizes((uint32_t)data->dimensions, (uint32_t)data->count, upper, sizes, &length)) {
        return false;
    }
    unsigned char header[LAYOUT_HEADER_SIZE] = {0};
    cache_header(header, snapshot);
    memcpy(header, LAYOUT_MAGIC, sizeof(LAYOUT_MAGIC));
    vdb_pack_le(header + 36, 4, graph->entry);
    vdb_pack_le(header + 40, 4, graph->top);
    vdb_pack_le(header + 44, 8, upper);
    char *cache = append_suffix(path, ".hnsw.layout");
    char *temporary = cache == NULL ? NULL : append_suffix(cache, ".tmp.XXXXXX");
    bool saved = false;
    if (temporary != NULL) {
        VdbFile file = vdb_file_temporary(temporary);
        if (file != VDB_FILE_INVALID) {
            bool written = vdb_file_write_at(file, header, sizeof(header), 0) &&
                           layout_payload(file, header, graph, sizes, true) && vdb_file_sync(file);
            /* Map the exact immutable file we wrote, before publication can
             * race another cache writer. Failure keeps the owned buffers. */
            if (written && !graph->mapped_links) {
                (void)map_layout(file, length, sizes, snapshot, graph);
            }
            bool closed = vdb_file_close(file);
            saved = written && closed && vdb_store_publish_cache(snapshot, path, temporary, cache);
            if (!saved) {
                vdb_file_remove_temp(temporary);
            }
        }
    }
    free(temporary);
    free(cache);
    return saved;
}
