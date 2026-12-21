#ifndef VDB_HNSW_INTERNAL_H
#define VDB_HNSW_INTERNAL_H

#include "vdb.h"

enum {
    M               = 12,
    BASE_DEGREE     = 2 * M,
    EF_CONSTRUCTION = 96,
    MAX_LAYER       = 16,
};

typedef struct {
    uint64_t upper_offset;
    uint8_t level;
    uint8_t degrees[MAX_LAYER + 1];
    uint8_t reserved[6];
} Node;

struct VdbGraph {
    const VdbData *data;
    Node          *nodes;
    uint32_t      *base_links;
    uint32_t      *upper_links;
    size_t         entry;
    unsigned       top;
    bool           mapped_links;
    bool           mapped_nodes;
};

typedef struct {
    uint32_t *words;
    bool      wide;
} NeighborList;

VdbGraph *vdb_graph_allocate(const VdbData *data);
bool vdb_graph_extend(VdbGraph *graph, size_t first);

/* Graphs outside the cache format's row range use two words per neighbor. */
static inline bool wide_neighbors(size_t count)
{
#if SIZE_MAX > UINT32_MAX
    return count > UINT32_MAX;
#else
    (void)count;
    return false;
#endif
}

static inline size_t neighbor_width(size_t count)
{
    return sizeof(uint32_t) * (wide_neighbors(count) ? 2 : 1);
}

static inline NeighborList neighbors_at(const VdbGraph *graph, size_t row, unsigned level,
                                         bool wide)
{
    size_t stride = wide ? 2 : 1;
    uint32_t *words = level == 0
        ? graph->base_links + row * BASE_DEGREE * stride
        : graph->upper_links + (graph->nodes[row].upper_offset + (level - 1) * M) * stride;
    return (NeighborList){.words = words, .wide = wide};
}

static inline size_t neighbor_row(NeighborList list, size_t slot)
{
    if (list.wide) {
        return (size_t)(list.words[2 * slot] | ((uint64_t)list.words[2 * slot + 1] << 32));
    }
    return list.words[slot];
}

static inline void set_neighbor(NeighborList list, size_t slot, size_t row)
{
    if (list.wide) {
        list.words[2 * slot + 1] = (uint32_t)((uint64_t)row >> 32);
        slot *= 2;
    }
    list.words[slot] = (uint32_t)row;
}

#endif
