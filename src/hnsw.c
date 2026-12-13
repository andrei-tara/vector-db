#include "hnsw_internal.h"
#include "distance_screen.h"

#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

enum { DISTANCE_BLOCK = 32, SCREEN_MIN_DIMENSIONS = 96 };

typedef struct {
    size_t   row;
    uint64_t id;
    double   distance;
} Candidate;

typedef struct {
    Candidate *items;
    size_t     count;
    size_t     capacity;
    bool       farthest_first;
} Heap;

struct VdbSearchWorkspace {
    uint32_t *visited;
    size_t capacity;
    uint32_t generation;
    Heap frontier;
    Heap nearest;
};

static bool closer(Candidate a, Candidate b)
{
    if (a.distance != b.distance) {
        return a.distance < b.distance;
    }
    if (a.id != b.id) {
        return a.id < b.id;
    }
    return a.row < b.row;
}

static int rank_candidate(const void *left, const void *right)
{
    Candidate a = *(const Candidate *)left;
    Candidate b = *(const Candidate *)right;
    return closer(a, b) ? -1 : closer(b, a);
}

static bool heap_precedes(const Heap *heap, Candidate a, Candidate b)
{
    return heap->farthest_first ? closer(b, a) : closer(a, b);
}

static bool heap_push(Heap *heap, Candidate item)
{
    if (heap->count == heap->capacity) {
        const size_t max_capacity = SIZE_MAX / sizeof(*heap->items);
        if (heap->capacity == max_capacity) {
            return false;
        }
        size_t capacity = 16;
        if (heap->capacity > 0) {
            capacity = heap->capacity > max_capacity / 2
                ? max_capacity
                : 2 * heap->capacity;
        }
        Candidate *items = realloc(heap->items, capacity * sizeof(*items));
        if (items == NULL) {
            return false;
        }
        heap->items    = items;
        heap->capacity = capacity;
    }

    size_t position = heap->count++;
    while (position > 0) {
        size_t parent = (position - 1) / 2;
        if (!heap_precedes(heap, item, heap->items[parent])) {
            break;
        }
        heap->items[position] = heap->items[parent];
        position              = parent;
    }
    heap->items[position] = item;
    return true;
}

static Candidate heap_pop(Heap *heap)
{
    Candidate first = heap->items[0];
    Candidate last  = heap->items[--heap->count];
    size_t position = 0;
    while (position < heap->count / 2) {
        size_t child = 2 * position + 1;
        if (child + 1 < heap->count &&
            heap_precedes(heap, heap->items[child + 1], heap->items[child])) {
            ++child;
        }
        if (!heap_precedes(heap, heap->items[child], last)) {
            break;
        }
        heap->items[position] = heap->items[child];
        position              = child;
    }
    heap->items[position] = last;
    return first;
}

static bool search_init(VdbSearchWorkspace *search, size_t count)
{
    *search = (VdbSearchWorkspace){.capacity = count, .nearest = {.farthest_first = true}};
    if (count > SIZE_MAX / sizeof(*search->visited)) {
        return false;
    }
    if (count != 0) {
        search->visited = calloc(count, sizeof(*search->visited));
    }
    return count == 0 || search->visited != NULL;
}

static void search_free(VdbSearchWorkspace *search)
{
    free(search->visited);
    free(search->frontier.items);
    free(search->nearest.items);
}

VdbSearchWorkspace *vdb_search_workspace_create(size_t capacity)
{
    VdbSearchWorkspace *workspace = malloc(sizeof(*workspace));
    if (workspace == NULL || !search_init(workspace, capacity)) {
        free(workspace);
        return NULL;
    }
    return workspace;
}

void vdb_search_workspace_free(VdbSearchWorkspace *workspace)
{
    if (workspace != NULL) {
        search_free(workspace);
        free(workspace);
    }
}

static const float *vector_at(const VdbGraph *graph, size_t row)
{
    return graph->data->vectors + row * graph->data->dimensions;
}

static Candidate candidate(const VdbGraph *graph, const float *query, size_t row)
{
    return (Candidate){
        .row      = row,
        .id       = graph->data->ids[row],
        .distance = vdb_distance(query, vector_at(graph, row), graph->data->dimensions),
    };
}

static size_t greedy_descent(
    const VdbGraph *graph,
    const float *query,
    size_t entry,
    unsigned level
)
{
    Candidate nearest = candidate(graph, query, entry);
    bool wide = wide_neighbors(graph->data->count);
    for (;;) {
        size_t from = nearest.row;
        NeighborList links = neighbors_at(graph, from, level, wide);
        size_t degree = graph->nodes[from].degrees[level];
        for (size_t i = 0; i < degree; ++i) {
            Candidate next = candidate(graph, query, neighbor_row(links, i));
            if (closer(next, nearest)) {
                nearest = next;
            }
        }
        if (nearest.row == from) {
            return from;
        }
    }
}

static bool search_layer(
    const VdbGraph *graph,
    VdbSearchWorkspace *search,
    const float *query,
    size_t entry,
    unsigned level,
    size_t ef,
    bool screen_distances
)
{
    search->frontier.count = 0;
    search->nearest.count  = 0;
    if (++search->generation == 0) {
        memset(search->visited, 0, search->capacity * sizeof(*search->visited));
        search->generation = 1;
    }

    Candidate start = candidate(graph, query, entry);
    search->visited[entry] = search->generation;
    if (!heap_push(&search->frontier, start) || !heap_push(&search->nearest, start)) {
        return false;
    }

    size_t dimensions = graph->data->dimensions;
    bool wide = wide_neighbors(graph->data->count);
    screen_distances = screen_distances && dimensions >= SCREEN_MIN_DIMENSIONS;
    /* A distance can only be pruned once the nearest heap is full. */
    double cutoff = screen_distances && ef == 1
        ? vdb_distance_cutoff(start.distance, dimensions) : FLT_MAX;
    while (search->frontier.count > 0) {
        Candidate current = heap_pop(&search->frontier);
        if (search->nearest.count == ef && closer(search->nearest.items[0], current)) {
            break;
        }

        NeighborList links = neighbors_at(graph, current.row, level, wide);
        size_t degree = graph->nodes[current.row].degrees[level];
        for (size_t i = 0; i < degree; ++i) {
            size_t row = neighbor_row(links, i);
            if (search->visited[row] == search->generation) {
                continue;
            }
            search->visited[row] = search->generation;
            if (vdb_distance_exceeds_cutoff(query, vector_at(graph, row), dimensions,
                                            DISTANCE_BLOCK, cutoff)) {
                continue;
            }
            Candidate next = candidate(graph, query, row);
            if (search->nearest.count == ef) {
                if (!closer(next, search->nearest.items[0])) {
                    continue;
                }
                (void)heap_pop(&search->nearest);
            }
            if (!heap_push(&search->frontier, next) || !heap_push(&search->nearest, next)) {
                return false;
            }
            if (screen_distances && search->nearest.count == ef) {
                cutoff = vdb_distance_cutoff(search->nearest.items[0].distance, dimensions);
            }
        }
    }

    qsort(search->nearest.items, search->nearest.count, sizeof(Candidate), rank_candidate);
    return true;
}

static size_t select_neighbors(
    const VdbGraph *graph,
    const Candidate *ranked,
    size_t count,
    size_t limit,
    NeighborList selected
)
{
    size_t length = 0;
    for (size_t i = 0; i < count && length < limit; ++i) {
        const float *proposed = vector_at(graph, ranked[i].row);
        bool diverse = true;
        for (size_t j = 0; j < length; ++j) {
            double distance = vdb_distance(
                proposed, vector_at(graph, neighbor_row(selected, j)), graph->data->dimensions
            );
            if (distance < ranked[i].distance) {
                diverse = false;
                break;
            }
        }
        if (diverse) {
            set_neighbor(selected, length++, ranked[i].row);
        }
    }

    /* Fill remaining slots with the closest candidates skipped by the heuristic. */
    for (size_t i = 0; i < count && length < limit; ++i) {
        size_t j = 0;
        while (j < length && neighbor_row(selected, j) != ranked[i].row) {
            ++j;
        }
        if (j == length) {
            set_neighbor(selected, length++, ranked[i].row);
        }
    }
    return length;
}

static void connect_back(VdbGraph *graph, size_t owner, size_t row, unsigned level, bool wide)
{
    NeighborList links = neighbors_at(graph, owner, level, wide);
    uint8_t *degree = &graph->nodes[owner].degrees[level];
    size_t limit = level == 0 ? BASE_DEGREE : M;
    if (*degree < limit) {
        set_neighbor(links, (*degree)++, row);
        return;
    }

    Candidate ranked[BASE_DEGREE + 1];
    const float *query = vector_at(graph, owner);
    for (size_t i = 0; i < limit; ++i) {
        ranked[i] = candidate(graph, query, neighbor_row(links, i));
    }
    ranked[limit] = candidate(graph, query, row);
    qsort(ranked, limit + 1, sizeof(*ranked), rank_candidate);
    *degree = (uint8_t)select_neighbors(graph, ranked, limit + 1, limit, links);
}

static bool insert_node(VdbGraph *graph, VdbSearchWorkspace *search, size_t row)
{
    const float *query = vector_at(graph, row);
    unsigned level = graph->top;
    size_t entry = graph->entry;
    bool wide = wide_neighbors(graph->data->count);
    while (level > graph->nodes[row].level) {
        entry = greedy_descent(graph, query, entry, level);
        --level;
    }

    for (;;) {
        if (!search_layer(graph, search, query, entry, level, EF_CONSTRUCTION, false)) {
            return false;
        }
        NeighborList links = neighbors_at(graph, row, level, wide);
        size_t degree = select_neighbors(
            graph, search->nearest.items, search->nearest.count, M, links
        );
        graph->nodes[row].degrees[level] = (uint8_t)degree;
        for (size_t i = 0; i < degree; ++i) {
            connect_back(graph, neighbor_row(links, i), row, level, wide);
        }
        if (level == 0) {
            break;
        }
        entry = search->nearest.items[0].row;
        --level;
    }

    if (graph->nodes[row].level > graph->top) {
        graph->entry = row;
        graph->top   = graph->nodes[row].level;
    }
    return true;
}

/* Continue to the next level with probability 1/M using a fixed seeded RNG. */
static uint8_t sample_level(uint64_t *random)
{
    uint8_t level = 0;
    while (level < MAX_LAYER) {
        *random ^= *random >> 12;
        *random ^= *random << 25;
        *random ^= *random >> 27;
        uint64_t value = *random * UINT64_C(2685821657736338717);
        if (value % M != 0) {
            break;
        }
        ++level;
    }
    return level;
}

static bool allocate_links(VdbGraph *graph)
{
    const size_t count = graph->data->count;
    const size_t width = neighbor_width(count);
    if (count > SIZE_MAX / sizeof(*graph->nodes) ||
        count > SIZE_MAX / width / BASE_DEGREE) {
        return false;
    }
    graph->nodes      = calloc(count, sizeof(*graph->nodes));
    graph->base_links = malloc(count * BASE_DEGREE * width);
    if (graph->nodes == NULL || graph->base_links == NULL) {
        return false;
    }

    uint64_t random = UINT64_C(0x9e3779b97f4a7c15);
    size_t upper_count = 0;
    size_t upper_limit = SIZE_MAX / width;
    for (size_t row = 0; row < count; ++row) {
        uint8_t level = sample_level(&random);
        size_t cells = (size_t)level * M;
        if (cells > upper_limit - upper_count) {
            return false;
        }
        graph->nodes[row].level        = level;
        graph->nodes[row].upper_offset = upper_count;
        upper_count += cells;
    }
    if (upper_count == 0) {
        return true;
    }
    graph->upper_links = malloc(upper_count * width);
    return graph->upper_links != NULL;
}

VdbGraph *vdb_graph_allocate(const VdbData *data)
{
    VdbGraph *graph = calloc(1, sizeof(*graph));
    if (graph == NULL) {
        return NULL;
    }
    graph->data = data;
    if (data->count != 0 && !allocate_links(graph)) {
        vdb_graph_free(graph);
        return NULL;
    }
    return graph;
}

VdbGraph *vdb_graph_build(const VdbData *data)
{
    VdbGraph *graph = vdb_graph_allocate(data);
    if (graph == NULL || data->count == 0) {
        return graph;
    }
    VdbSearchWorkspace search;
    if (!search_init(&search, data->count)) {
        vdb_graph_free(graph);
        return NULL;
    }
    graph->top = graph->nodes[0].level;
    for (size_t row = 1; row < data->count; ++row) {
        if (!insert_node(graph, &search, row)) {
            search_free(&search);
            vdb_graph_free(graph);
            return NULL;
        }
    }
    search_free(&search);
    return graph;
}

void vdb_graph_free(VdbGraph *graph)
{
    if (graph == NULL) {
        return;
    }
    free(graph->nodes);
    free(graph->base_links);
    free(graph->upper_links);
    free(graph);
}

size_t vdb_graph_search_with_workspace(
    const VdbGraph *graph,
    VdbSearchWorkspace *workspace,
    const float *query,
    size_t k,
    size_t ef,
    const uint32_t *tag,
    VdbHit *out
)
{
    size_t count = graph->data->count;
    if (count == 0 || k == 0) {
        return 0;
    }
    if (workspace == NULL) {
        return vdb_graph_search(graph, query, k, ef, tag, out);
    }
    if (count > workspace->capacity) {
        return SIZE_MAX;
    }
    if (ef < k) {
        ef = k;
    }
    if (ef > count) {
        ef = count;
    }

    size_t entry = graph->entry;
    for (unsigned level = graph->top; level > 0; --level) {
        entry = greedy_descent(graph, query, entry, level);
    }
    if (!search_layer(graph, workspace, query, entry, 0, ef, true)) {
        return SIZE_MAX;
    }

    size_t found = 0;
    for (size_t i = 0; i < workspace->nearest.count && found < k; ++i) {
        Candidate hit = workspace->nearest.items[i];
        if (tag != NULL && graph->data->tags[hit.row] != *tag) {
            continue;
        }
        out[found++] = (VdbHit){
            .id       = hit.id,
            .distance = hit.distance,
        };
    }
    return found;
}

size_t vdb_graph_search(const VdbGraph *graph, const float *query, size_t k,
                        size_t ef, const uint32_t *tag, VdbHit *out)
{
    size_t count = graph->data->count;
    if (count == 0 || k == 0) {
        return 0;
    }
    VdbSearchWorkspace workspace;
    if (!search_init(&workspace, count)) {
        return SIZE_MAX;
    }
    size_t found = vdb_graph_search_with_workspace(graph, &workspace, query, k, ef, tag, out);
    search_free(&workspace);
    return found;
}
