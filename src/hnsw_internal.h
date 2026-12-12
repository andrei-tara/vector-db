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
    size_t  upper_offset;
    uint8_t level;
    uint8_t degrees[MAX_LAYER + 1];
} Node;

struct VdbGraph {
    const VdbData *data;
    Node          *nodes;
    size_t        *base_links;
    size_t        *upper_links;
    size_t         entry;
    unsigned       top;
};

VdbGraph *vdb_graph_allocate(const VdbData *data);

static inline size_t *neighbors_at(const VdbGraph *graph, size_t row, unsigned level)
{
    if (level == 0) {
        return graph->base_links + row * BASE_DEGREE;
    }
    return graph->upper_links + graph->nodes[row].upper_offset + (level - 1) * M;
}

#endif
