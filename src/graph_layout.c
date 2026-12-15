#include "hnsw_internal.h"

#include <stdlib.h>
#include <string.h>

enum { LAYOUT_GROUP_ROWS = 128 };

/* Place a bounded breadth-first neighborhood at a time. A bound keeps
 * later neighborhoods from merging into one wide frontier. */
static void order_rows(const VdbGraph *graph, uint32_t *order, uint32_t *position)
{
    size_t count = graph->data->count;
    size_t end = 0;
    size_t seed = graph->entry;
    for (size_t next_seed = 0; end < count;) {
        size_t head = end;
        size_t limit = count - end > LAYOUT_GROUP_ROWS ? end + LAYOUT_GROUP_ROWS : count;
        order[end] = (uint32_t)seed;
        position[seed] = (uint32_t)end++;
        while (head < end && end < limit) {
            size_t row = order[head++];
            NeighborList links = neighbors_at(graph, row, 0, false);
            for (size_t i = 0; i < graph->nodes[row].degrees[0] && end < limit; ++i) {
                uint32_t neighbor = links.words[i];
                if (position[neighbor] == UINT32_MAX) {
                    order[end] = neighbor;
                    position[neighbor] = (uint32_t)end++;
                }
            }
        }
        while (next_seed < count && position[next_seed] != UINT32_MAX) {
            ++next_seed;
        }
        seed = next_seed;
    }
}

static void remap_links(VdbGraph *graph, const uint32_t *position)
{
    for (size_t row = 0; row < graph->data->count; ++row) {
        const Node *node = &graph->nodes[row];
        for (unsigned level = 0; level <= node->level; ++level) {
            uint32_t *links = neighbors_at(graph, row, level, false).words;
            for (size_t i = 0; i < node->degrees[level]; ++i) {
                links[i] = position[links[i]];
            }
        }
    }
    graph->entry = position[graph->entry];
}

/* Rotate each permutation cycle with space for one vector and one node. */
static void permute_rows(VdbGraph *graph, uint32_t *order)
{
    const VdbData *data = graph->data;
    size_t dimensions = data->dimensions;
    size_t vector_bytes = dimensions * sizeof(float);
    float vector[VDB_MAX_DIMENSIONS];
    uint32_t links[BASE_DEGREE];
    for (size_t first = 0; first < data->count; ++first) {
        if (order[first] == first) {
            continue;
        }
        Node node = graph->nodes[first];
        uint64_t id = data->ids[first];
        uint32_t tag = data->tags == NULL ? 0 : data->tags[first];
        memcpy(vector, data->vectors + first * dimensions, vector_bytes);
        memcpy(links, graph->base_links + first * BASE_DEGREE, node.degrees[0] * sizeof(*links));
        size_t row = first;
        while (order[row] != first) {
            size_t source = order[row];
            graph->nodes[row] = graph->nodes[source];
            data->ids[row] = data->ids[source];
            if (data->tags != NULL) {
                data->tags[row] = data->tags[source];
            }
            memcpy(data->vectors + row * dimensions, data->vectors + source * dimensions, vector_bytes);
            memcpy(graph->base_links + row * BASE_DEGREE, graph->base_links + source * BASE_DEGREE,
                   graph->nodes[source].degrees[0] * sizeof(*links));
            order[row] = (uint32_t)row;
            row = source;
        }
        graph->nodes[row] = node;
        data->ids[row] = id;
        if (data->tags != NULL) {
            data->tags[row] = tag;
        }
        memcpy(data->vectors + row * dimensions, vector, vector_bytes);
        memcpy(graph->base_links + row * BASE_DEGREE, links, node.degrees[0] * sizeof(*links));
        order[row] = (uint32_t)row;
    }
}

bool vdb_graph_reorder(VdbGraph *graph)
{
    if (graph->mapped_links) {
        return false;
    }
    size_t count = graph->data->count;
    if (count < 2) {
        return true;
    }
    if (wide_neighbors(count) || count > SIZE_MAX / sizeof(uint32_t) ||
        graph->data->dimensions > VDB_MAX_DIMENSIONS) {
        return false;
    }
    size_t bytes = count * sizeof(uint32_t);
    uint32_t *order = malloc(bytes);
    uint32_t *position = malloc(bytes);
    if (order == NULL || position == NULL) {
        free(order);
        free(position);
        return false;
    }
    memset(position, 0xff, bytes);
    order_rows(graph, order, position);
    remap_links(graph, position);
    free(position);
    permute_rows(graph, order);
    free(order);
    return true;
}
