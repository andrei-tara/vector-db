#include "hnsw_internal.h"

#include <stdlib.h>

VdbGraph *vdb_import_faiss_graph(const VdbData *data, const int *levels,
                                 const uint64_t *offsets, const int *neighbors,
                                 uint64_t neighbor_count, size_t entry, unsigned top)
{
    size_t count = data->count;
    bool wide = wide_neighbors(count);
    size_t width = neighbor_width(count);
    if (entry >= count || top > MAX_LAYER ||
        count > SIZE_MAX / sizeof(Node) || count > SIZE_MAX / BASE_DEGREE / width ||
        offsets[0] != 0 ||
        offsets[count] != neighbor_count) {
        return NULL;
    }
    VdbGraph *graph = calloc(1, sizeof(*graph));
    if (graph == NULL) {
        return NULL;
    }
    graph->data = data;
    graph->entry = entry;
    graph->top = top;
    graph->nodes = calloc(count, sizeof(*graph->nodes));
    graph->base_links = malloc(count * BASE_DEGREE * width);
    if (graph->nodes == NULL || graph->base_links == NULL) {
        goto failed;
    }

    size_t upper_count = 0;
    for (size_t row = 0; row < count; ++row) {
        if (levels[row] <= 0 || levels[row] > (int)top + 1) {
            goto failed;
        }
        unsigned level = (unsigned)levels[row] - 1;
        size_t upper = (size_t)level * M;
        uint64_t span = BASE_DEGREE + upper;
        if (offsets[row] > offsets[row + 1] || offsets[row + 1] - offsets[row] != span ||
            upper > SIZE_MAX / width - upper_count) {
            goto failed;
        }
        graph->nodes[row].level = (uint8_t)level;
        graph->nodes[row].upper_offset = upper_count;
        upper_count += upper;
    }
    if (graph->nodes[entry].level != top) {
        goto failed;
    }
    if (upper_count != 0) {
        graph->upper_links = malloc(upper_count * width);
        if (graph->upper_links == NULL) {
            goto failed;
        }
    }

    for (size_t row = 0; row < count; ++row) {
        const int *edges = neighbors + offsets[row];
        for (unsigned level = 0; level <= graph->nodes[row].level; ++level) {
            NeighborList links = neighbors_at(graph, row, level, wide);
            size_t capacity = level == 0 ? BASE_DEGREE : M;
            uint8_t degree = 0;
            for (size_t slot = 0; slot < capacity; ++slot) {
                int neighbor = *edges++;
                if (neighbor == -1) {
                    continue;
                }
                if (neighbor < 0 || (size_t)neighbor >= count || (size_t)neighbor == row ||
                    graph->nodes[neighbor].level < level) {
                    goto failed;
                }
                set_neighbor(links, degree++, (size_t)neighbor);
            }
            graph->nodes[row].degrees[level] = degree;
        }
    }
    return graph;

failed:
    vdb_graph_free(graph);
    return NULL;
}
