/* Exercise visit words and the shortlist/heap boundary without building
 * a large random graph. Two overlapping paths descend to the final row. */
#include "hnsw_internal.h"

#include <stdio.h>
#include <stdlib.h>

enum { DIM = 96, K = 10, PATH_ROWS = 1600 };

static bool run(size_t count)
{
    VdbData data = {.dimensions = DIM, .count = count};
    data.vectors = calloc(count * DIM, sizeof(*data.vectors));
    data.ids = calloc(count, sizeof(*data.ids));
    data.tags = calloc(count, sizeof(*data.tags));
    VdbGraph *graph = vdb_graph_allocate(&data);
    VdbSearchWorkspace *workspace = vdb_search_workspace_create(count);
    bool ok = data.vectors && data.ids && data.tags && graph && workspace;
    if (!ok) goto cleanup;

    /* Include bit 31, bit 0 and the last, possibly partial, visit word.
     * Every row after the first two has two incoming links. A repeated
     * visit would give duplicate hits. */
    graph->entry = count - PATH_ROWS;
    for (size_t i = graph->entry; i < count; ++i) {
        size_t rank = count - i;
        data.ids[i] = rank;
        data.tags[i] = (uint32_t)(rank % 2);
        data.vectors[i * DIM] = (float)rank;
        NeighborList links = neighbors_at(graph, i, 0, false);
        for (size_t j = 1; j <= 2 && i + j < count; ++j) {
            set_neighbor(links, j - 1, i + j);
            graph->nodes[i].degrees[0]++;
        }
    }

    const size_t widths[] = {256, 257, 394, 1536, 1537, 1149, 95, 394};
    float query[DIM] = {0};
    uint32_t even = 0;
    for (size_t i = 0; i < sizeof(widths) / sizeof(widths[0]); ++i) {
        for (size_t step = 1; step <= 2; ++step) {
            VdbHit hits[K];
            size_t n = vdb_graph_search_with_workspace(graph, workspace, query, K, widths[i],
                                                       step == 1 ? NULL : &even, hits);
            ok = n == K;
            for (size_t j = 0; ok && j < K; ++j) {
                size_t rank = (j + 1) * step;
                ok = hits[j].id == rank && hits[j].distance == (double)(rank * rank);
            }
            if (!ok) {
                fprintf(stderr, "Unexpected hits for count=%zu ef=%zu step=%zu\n",
                        count, widths[i], step);
                goto cleanup;
            }
        }
    }

cleanup:
    vdb_search_workspace_free(workspace);
    vdb_graph_free(graph);
    free(data.vectors);
    free(data.ids);
    free(data.tags);
    return ok;
}

/* A path through every row with ef=count makes the entire ordering
 * observable. Interleave disjoint distances, almost equal distances,
 * ties resolved by ID and squared distances outside float range. */
static bool compare_exact(void)
{
    enum { LIMIT = 1536 };
    static float vectors[LIMIT * DIM];
    static uint64_t ids[LIMIT];
    static VdbHit actual[LIMIT], expected[LIMIT];
    const float query[DIM] = {0};
    const size_t widths[] = {31, 32, 33, 95, 96, 97, 256, 257, 394, 1149, LIMIT};
    for (size_t i = 0; i < LIMIT; ++i) {
        ids[i] = LIMIT - i;
        vectors[i * DIM] = i % 13 == 0 ? 1e20f : (float)((i * 37) % 11);
        vectors[i * DIM + 1] = (float)(i % 7) / 65536.0f;
    }
    for (size_t j = 0; j < sizeof(widths) / sizeof(widths[0]); ++j) {
        size_t n = widths[j];
        VdbData data = {.dimensions = DIM, .count = n, .ids = ids, .vectors = vectors};
        VdbGraph *graph = vdb_graph_allocate(&data);
        if (!graph) return false;
        for (size_t i = 0; i + 1 < n; ++i) {
            set_neighbor(neighbors_at(graph, i, 0, false), 0, i + 1);
            graph->nodes[i].degrees[0] = 1;
        }
        size_t found = vdb_graph_search(graph, query, n, n, NULL, actual);
        vdb_graph_free(graph);
        if (found != n || vdb_exact(&data, query, n, NULL, expected) != n) return false;
        for (size_t i = 0; i < n; ++i) {
            if (actual[i].id != expected[i].id || actual[i].distance != expected[i].distance) {
                fprintf(stderr, "Ranking mismatch at ef=%zu position=%zu\n", n, i);
                return false;
            }
        }
    }
    return true;
}

int main(void)
{
    return compare_exact() && run(65536) && run(65537) && run(65568) ? 0 : 1;
}
