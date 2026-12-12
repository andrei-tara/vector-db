#include "vdb.h"

#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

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

typedef struct {
    size_t *visited;
    size_t  generation;
    Heap    frontier;
    Heap    nearest;
} Search;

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

static bool search_init(Search *search, size_t count)
{
    *search = (Search){0};
    if (count > SIZE_MAX / sizeof(*search->visited)) {
        return false;
    }
    search->visited                = calloc(count, sizeof(*search->visited));
    search->nearest.farthest_first = true;
    return search->visited != NULL;
}

static void search_free(Search *search)
{
    free(search->visited);
    free(search->frontier.items);
    free(search->nearest.items);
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

static size_t *neighbors_at(const VdbGraph *graph, size_t row, unsigned level)
{
    if (level == 0) {
        return graph->base_links + row * BASE_DEGREE;
    }
    return graph->upper_links + graph->nodes[row].upper_offset + (level - 1) * M;
}

static size_t greedy_descent(
    const VdbGraph *graph,
    const float *query,
    size_t entry,
    unsigned level
)
{
    Candidate nearest = candidate(graph, query, entry);
    for (;;) {
        size_t from = nearest.row;
        const size_t *links = neighbors_at(graph, from, level);
        size_t degree = graph->nodes[from].degrees[level];
        for (size_t i = 0; i < degree; ++i) {
            Candidate next = candidate(graph, query, links[i]);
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
    Search *search,
    const float *query,
    size_t entry,
    unsigned level,
    size_t ef
)
{
    search->frontier.count = 0;
    search->nearest.count  = 0;
    if (++search->generation == 0) {
        memset(search->visited, 0, graph->data->count * sizeof(*search->visited));
        search->generation = 1;
    }

    Candidate start = candidate(graph, query, entry);
    search->visited[entry] = search->generation;
    if (!heap_push(&search->frontier, start) || !heap_push(&search->nearest, start)) {
        return false;
    }

    while (search->frontier.count > 0) {
        Candidate current = heap_pop(&search->frontier);
        if (search->nearest.count == ef && closer(search->nearest.items[0], current)) {
            break;
        }

        const size_t *links = neighbors_at(graph, current.row, level);
        size_t degree = graph->nodes[current.row].degrees[level];
        for (size_t i = 0; i < degree; ++i) {
            size_t row = links[i];
            if (search->visited[row] == search->generation) {
                continue;
            }
            search->visited[row] = search->generation;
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
    size_t *selected
)
{
    size_t length = 0;
    for (size_t i = 0; i < count && length < limit; ++i) {
        const float *proposed = vector_at(graph, ranked[i].row);
        bool diverse = true;
        for (size_t j = 0; j < length; ++j) {
            double distance = vdb_distance(
                proposed, vector_at(graph, selected[j]), graph->data->dimensions
            );
            if (distance < ranked[i].distance) {
                diverse = false;
                break;
            }
        }
        if (diverse) {
            selected[length++] = ranked[i].row;
        }
    }

    /* Fill remaining slots with the closest candidates skipped by the heuristic. */
    for (size_t i = 0; i < count && length < limit; ++i) {
        size_t j = 0;
        while (j < length && selected[j] != ranked[i].row) {
            ++j;
        }
        if (j == length) {
            selected[length++] = ranked[i].row;
        }
    }
    return length;
}

static void connect_back(VdbGraph *graph, size_t owner, size_t row, unsigned level)
{
    size_t *links = neighbors_at(graph, owner, level);
    uint8_t *degree = &graph->nodes[owner].degrees[level];
    size_t limit = level == 0 ? BASE_DEGREE : M;
    if (*degree < limit) {
        links[(*degree)++] = row;
        return;
    }

    Candidate ranked[BASE_DEGREE + 1];
    const float *query = vector_at(graph, owner);
    for (size_t i = 0; i < limit; ++i) {
        ranked[i] = candidate(graph, query, links[i]);
    }
    ranked[limit] = candidate(graph, query, row);
    qsort(ranked, limit + 1, sizeof(*ranked), rank_candidate);
    *degree = (uint8_t)select_neighbors(graph, ranked, limit + 1, limit, links);
}

static bool insert_node(VdbGraph *graph, Search *search, size_t row)
{
    const float *query = vector_at(graph, row);
    unsigned level = graph->top;
    size_t entry = graph->entry;
    while (level > graph->nodes[row].level) {
        entry = greedy_descent(graph, query, entry, level);
        --level;
    }

    for (;;) {
        if (!search_layer(graph, search, query, entry, level, EF_CONSTRUCTION)) {
            return false;
        }
        size_t *links = neighbors_at(graph, row, level);
        size_t degree = select_neighbors(
            graph, search->nearest.items, search->nearest.count, M, links
        );
        graph->nodes[row].degrees[level] = (uint8_t)degree;
        for (size_t i = 0; i < degree; ++i) {
            connect_back(graph, links[i], row, level);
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
    if (count > SIZE_MAX / sizeof(*graph->nodes) ||
        count > SIZE_MAX / sizeof(*graph->base_links) / BASE_DEGREE) {
        return false;
    }
    graph->nodes      = calloc(count, sizeof(*graph->nodes));
    graph->base_links = malloc(count * BASE_DEGREE * sizeof(*graph->base_links));
    if (graph->nodes == NULL || graph->base_links == NULL) {
        return false;
    }

    uint64_t random = UINT64_C(0x9e3779b97f4a7c15);
    size_t upper_count = 0;
    size_t upper_limit = SIZE_MAX / sizeof(*graph->upper_links);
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
    graph->upper_links = malloc(upper_count * sizeof(*graph->upper_links));
    return graph->upper_links != NULL;
}

VdbGraph *vdb_graph_build(const VdbData *data)
{
    VdbGraph *graph = calloc(1, sizeof(*graph));
    if (graph == NULL) {
        return NULL;
    }
    graph->data = data;
    if (data->count == 0) {
        return graph;
    }

    Search search;
    if (!allocate_links(graph) || !search_init(&search, data->count)) {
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

size_t vdb_graph_search(
    const VdbGraph *graph,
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
    Search search;
    if (!search_init(&search, count)) {
        return SIZE_MAX;
    }
    if (!search_layer(graph, &search, query, entry, 0, ef)) {
        search_free(&search);
        return SIZE_MAX;
    }

    size_t found = 0;
    for (size_t i = 0; i < search.nearest.count && found < k; ++i) {
        Candidate hit = search.nearest.items[i];
        if (tag != NULL && graph->data->tags[hit.row] != *tag) {
            continue;
        }
        out[found++] = (VdbHit){
            .id       = hit.id,
            .distance = hit.distance,
        };
    }
    search_free(&search);
    return found;
}
