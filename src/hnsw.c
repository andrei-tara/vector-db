#include "hnsw_internal.h"
#include "distance_screen.h"
#include "hnsw_x86.h"

#define VDB_HNSW_SIMD (VDB_ARM64_DISTANCE_SIMD || VDB_X86_HNSW)

#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

enum {
    DISTANCE_BLOCK = 32,
    WIDE_DISTANCE_BLOCK = 64,
    SCREEN_MIN_DIMENSIONS = 96,
    WIDE_DIMENSIONS = 256,
};

typedef struct {
    float lower;
    float upper;
} DistanceBounds;

typedef struct {
    size_t   row;
    uint64_t id;
    union {
        double distance;
        DistanceBounds bounds;
    };
} Candidate;

typedef struct {
    const VdbData *data;
    const float *query;
#if VDB_X86_HNSW
    VdbScoreRows score;
#endif
} DistanceOrder;

typedef struct {
    Candidate *items;
    size_t     count;
    size_t     capacity;
} Heap;

typedef enum { CLOSEST_FIRST, FARTHEST_FIRST } HeapDirection;

/* Inline the heap hot path so the frontier and result heap each have a
 * fixed comparison direction. Keep the ordered-distance fallback out of it. */
#if VDB_HNSW_SIMD
#define HEAP_INLINE static inline __attribute__((always_inline))
#else
#define HEAP_INLINE static inline
#endif

struct VdbSearchWorkspace {
    void *visited;
    size_t capacity;
    uint32_t generation;
    Heap frontier;
    Heap nearest;
#if VDB_HNSW_SIMD
    struct ShortCandidate *shortlist;
#endif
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

#if VDB_HNSW_SIMD
static __attribute__((noinline)) bool resolve_distance_order(Candidate a, Candidate b,
                                                             const DistanceOrder *order)
{
    if (a.row == b.row) {
        return false;
    }
    /* Overlapping bounds and overflow both require the ordered distance. */
    const VdbData *data = order->data;
    size_t dimensions = data->dimensions;
    a.distance = vdb_distance(order->query, data->vectors + a.row * dimensions, dimensions);
    b.distance = vdb_distance(order->query, data->vectors + b.row * dimensions, dimensions);
    a.id = data->ids[a.row];
    b.id = data->ids[b.row];
    return closer(a, b);
}
#endif

HEAP_INLINE bool search_closer(Candidate a, Candidate b, const DistanceOrder *order)
{
#if VDB_HNSW_SIMD
    if (order != NULL) {
        bool earlier = a.bounds.upper < b.bounds.lower;
        bool later = b.bounds.upper < a.bounds.lower;
        /* Check both bounds before branching to the ordered fallback. */
        if (earlier | later) {
            return earlier;
        }
        return resolve_distance_order(a, b, order);
    }
#else
    (void)order;
#endif
    return closer(a, b);
}

static int rank_candidate(const void *left, const void *right)
{
    Candidate a = *(const Candidate *)left;
    Candidate b = *(const Candidate *)right;
    return closer(a, b) ? -1 : closer(b, a);
}

HEAP_INLINE bool heap_precedes(Candidate a, Candidate b, const DistanceOrder *order,
                               HeapDirection direction)
{
    return direction == FARTHEST_FIRST ? search_closer(b, a, order) : search_closer(a, b, order);
}

HEAP_INLINE bool heap_push(Heap *heap, Candidate item, const DistanceOrder *order,
                           HeapDirection direction)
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
        if (!heap_precedes(item, heap->items[parent], order, direction)) {
            break;
        }
        heap->items[position] = heap->items[parent];
        position              = parent;
    }
    heap->items[position] = item;
    return true;
}

HEAP_INLINE void heap_replace_root(Heap *heap, Candidate last, const DistanceOrder *order,
                                   HeapDirection direction)
{
    size_t position = 0;
    while (position < heap->count / 2) {
        size_t child = 2 * position + 1;
        if (child + 1 < heap->count &&
            heap_precedes(heap->items[child + 1], heap->items[child], order, direction)) {
            ++child;
        }
        if (!heap_precedes(heap->items[child], last, order, direction)) {
            break;
        }
        heap->items[position] = heap->items[child];
        position              = child;
    }
    heap->items[position] = last;
}

HEAP_INLINE Candidate heap_pop(Heap *heap, const DistanceOrder *order,
                               HeapDirection direction)
{
    Candidate first = heap->items[0];
    Candidate last = heap->items[--heap->count];
    heap_replace_root(heap, last, order, direction);
    return first;
}

/* Keep byte generations for small indexes. Above 64 Ki rows, one word
 * covers 32 neighboring rows. Its high half identifies the search and its
 * low half records visits. A stale word is reset on first touch, avoiding
 * both random writes to a generation per row and a full clear per query. */
enum { BYTE_MARK_LIMIT = 65536, VISITS_PER_WORD = 32 };

static size_t visit_bytes(size_t count)
{
    if (count <= BYTE_MARK_LIMIT) return count;
    size_t words = (count - 1) / VISITS_PER_WORD + 1;
    return words * sizeof(uint64_t);
}

HEAP_INLINE bool visit(VdbSearchWorkspace *search, size_t row)
{
    if (search->capacity <= BYTE_MARK_LIMIT) {
        uint8_t *marks = search->visited;
        bool fresh = marks[row] != (uint8_t)search->generation;
        marks[row] = (uint8_t)search->generation;
        return fresh;
    }
    uint64_t *words = search->visited;
    size_t index = row / VISITS_PER_WORD;
    uint64_t word = words[index];
    uint32_t bits = (word >> 32) == search->generation ? (uint32_t)word : 0;
    uint32_t mask = UINT32_C(1) << (row % VISITS_PER_WORD);
    words[index] = ((uint64_t)search->generation << 32) | (bits | mask);
    return (bits & mask) == 0;
}

static void advance_visited(VdbSearchWorkspace *search)
{
    bool small = search->capacity <= BYTE_MARK_LIMIT;
    if (++search->generation == 0 || (small && search->generation > UINT8_MAX)) {
        memset(search->visited, 0, visit_bytes(search->capacity));
        search->generation = 1;
    }
}

static bool search_init(VdbSearchWorkspace *search, size_t count)
{
    *search = (VdbSearchWorkspace){.capacity = count};
    if (count != 0) search->visited = calloc(1, visit_bytes(count));
    return count == 0 || search->visited != NULL;
}

static void search_free(VdbSearchWorkspace *search)
{
    free(search->visited);
    free(search->frontier.items);
    free(search->nearest.items);
#if VDB_HNSW_SIMD
    free(search->shortlist);
#endif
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

#if VDB_HNSW_SIMD
enum { SIMD_NARROW_DIMENSIONS = 96 };

/* Across both supported widths, each accumulator has at most 32 terms
 * and the reduction has at most five levels.
 * Leave room for subtraction, FMA, reduction and bound rounding. The
 * absolute margin covers underflow, including when subnormals round to zero. */
static const float bound_relative = 4.0f * FLT_EPSILON * (VDB_SIMD_DIMENSIONS / 8 + 8);
static const float bound_absolute = 8.0f * FLT_MIN * VDB_SIMD_DIMENSIONS;

static DistanceBounds distance_bounds(float estimate)
{
    float margin = estimate * bound_relative + bound_absolute;
    return (DistanceBounds){estimate - margin, estimate + margin};
}
#endif

static Candidate query_candidate(const VdbGraph *graph, const float *query, size_t row,
                                 const DistanceOrder *order)
{
#if VDB_HNSW_SIMD
    if (order != NULL) {
#if VDB_X86_HNSW
        float estimate;
        order->score(query, graph->data->vectors, graph->data->dimensions, &row, 1, &estimate);
#else
        const float *vector = vector_at(graph, row);
        float estimate = graph->data->dimensions == SIMD_NARROW_DIMENSIONS
            ? vdb_simd_distance(query, vector, SIMD_NARROW_DIMENSIONS)
            : vdb_simd_distance(query, vector, VDB_SIMD_DIMENSIONS);
#endif
        return (Candidate){.row = row, .bounds = distance_bounds(estimate)};
    }
#else
    (void)order;
#endif
    return candidate(graph, query, row);
}

static size_t greedy_descent(
    const VdbGraph *graph,
    const float *query,
    size_t entry,
    unsigned level,
    bool screen_distances,
    const DistanceOrder *order
)
{
    Candidate nearest = query_candidate(graph, query, entry, order);
    size_t dimensions = graph->data->dimensions;
    size_t block_size = dimensions >= WIDE_DIMENSIONS ? WIDE_DISTANCE_BLOCK : DISTANCE_BLOCK;
    screen_distances = screen_distances && order == NULL && dimensions >= SCREEN_MIN_DIMENSIONS;
    double cutoff = screen_distances ? vdb_distance_cutoff(nearest.distance, dimensions) : FLT_MAX;
    bool wide = wide_neighbors(graph->data->count);
    for (;;) {
        size_t from = nearest.row;
        NeighborList links = neighbors_at(graph, from, level, wide);
        size_t degree = graph->nodes[from].degrees[level];
#if VDB_X86_HNSW
        if (order != NULL) {
            /* Score one adjacency list per call. Preserve traversal order
             * and the exact fallback for overlapping distance bounds. */
            size_t rows[BASE_DEGREE];
            float estimates[BASE_DEGREE];
            for (size_t i = 0; i < degree; ++i) {
                rows[i] = neighbor_row(links, i);
                const float *v = vector_at(graph, rows[i]);
                __builtin_prefetch(v, 0, 1);
                if (dimensions == SIMD_NARROW_DIMENSIONS) {
                    /* Upper layers score every neighbor. Request the remaining
                     * cache lines before starting the first distance chain. */
                    __builtin_prefetch(v + 16, 0, 3);
                    __builtin_prefetch(v + 32, 0, 3);
                    __builtin_prefetch(v + 48, 0, 3);
                    __builtin_prefetch(v + 64, 0, 3);
                    __builtin_prefetch(v + 80, 0, 3);
                }
            }
            order->score(query, graph->data->vectors, dimensions, rows, degree, estimates);
            for (size_t i = 0; i < degree; ++i) {
                Candidate next = {.row = rows[i], .bounds = distance_bounds(estimates[i])};
                if (search_closer(next, nearest, order)) nearest = next;
            }
            if (nearest.row == from) return from;
            continue;
        }
#endif
        for (size_t i = 0; i < degree; ++i) {
            size_t row = neighbor_row(links, i);
            if (screen_distances &&
                vdb_distance_exceeds_cutoff(query, vector_at(graph, row), dimensions,
                                            block_size, cutoff)) {
                continue;
            }
            Candidate next = query_candidate(graph, query, row, order);
            if (search_closer(next, nearest, order)) {
                nearest = next;
                if (screen_distances) {
                    cutoff = vdb_distance_cutoff(nearest.distance, dimensions);
                }
            }
        }
        if (nearest.row == from) {
            return from;
        }
    }
}

#if VDB_HNSW_SIMD
enum { SHORTLIST_LIMIT = 64, LOCAL_SHORTLIST = 256, NARROW_SHORTLIST_LIMIT = 1536 };

typedef struct ShortCandidate {
    uint32_t row;
    DistanceBounds bounds;
    bool expanded;
} ShortCandidate;

typedef struct {
    ShortCandidate *items;
    size_t count;
    size_t next;
} Shortlist;

static bool short_closer(ShortCandidate a, ShortCandidate b, const DistanceOrder *order)
{
    if (a.bounds.upper < b.bounds.lower) {
        return true;
    }
    if (b.bounds.upper < a.bounds.lower) {
        return false;
    }
    return search_closer((Candidate){.row = a.row, .bounds = a.bounds},
                         (Candidate){.row = b.row, .bounds = b.bounds}, order);
}

static void shortlist_insert(Shortlist *list, ShortCandidate hit, size_t ef,
                             const DistanceOrder *order)
{
    if (list->count == ef && !short_closer(hit, list->items[ef - 1], order)) {
        return;
    }
    /* Find an upper bound on the insertion position with one comparison
     * per probe. A disjoint earlier hit rules out the probe and everything
     * after it. On overlap, stepping right can only overestimate the rank.
     * Each step halves the remaining span, even if bounds overlap. */
    size_t lo = 0, span = list->count;
    while (span != 0) {
        size_t step = (span + 1) / 2;
        size_t probe = lo + step;
        lo = hit.bounds.upper < list->items[probe - 1].bounds.lower ? lo : probe;
        span -= step;
    }
    /* A strictly closer predecessor certifies the position. Otherwise
     * search the prefix in exact order, including ties and overflow. */
    if (lo != 0 && !(list->items[lo - 1].bounds.upper < hit.bounds.lower)) {
        size_t hi = lo;
        lo = 0;
        while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2;
            if (short_closer(hit, list->items[mid], order)) {
                hi = mid;
            } else {
                lo = mid + 1;
            }
        }
    }
    if (list->count < ef) {
        ++list->count;
    }
    if (lo + 1 < list->count) {
        memmove(list->items + lo + 1, list->items + lo,
                (list->count - lo - 1) * sizeof(list->items[0]));
    }
    list->items[lo] = hit;
    if (lo < list->next) {
        list->next = lo;
    }
}

static bool push_query_neighbor(VdbSearchWorkspace *search, size_t ef, Candidate next,
                                const DistanceOrder *order)
{
    if (search->nearest.count == ef) {
        if (!search_closer(next, search->nearest.items[0], order)) {
            return true;
        }
        heap_replace_root(&search->nearest, next, order, FARTHEST_FIRST);
    } else if (!heap_push(&search->nearest, next, order, FARTHEST_FIRST)) {
        return false;
    }
    return heap_push(&search->frontier, next, order, CLOSEST_FIRST);
}

static inline __attribute__((always_inline)) bool offer_query_neighbor(
    VdbSearchWorkspace *search, Shortlist *list, size_t ef,
    size_t row, float estimate, const DistanceOrder *order)
{
    DistanceBounds bounds = distance_bounds(estimate);
    if (list != NULL) {
        shortlist_insert(list, (ShortCandidate){.row = (uint32_t)row, .bounds = bounds}, ef, order);
        return true;
    }
    return push_query_neighbor(search, ef, (Candidate){.row = row, .bounds = bounds}, order);
}

/* Keep the heap and shortlist admission branches specialized at their callers. */
static inline __attribute__((always_inline)) bool score_query_neighbors(
    const VdbGraph *graph,
    VdbSearchWorkspace *search,
    size_t ef,
    NeighborList links,
    size_t degree,
    size_t dimensions,
    const DistanceOrder *order,
    Shortlist *list
)
{
    /* Start the first cache line of each short vector while collecting
     * unvisited rows. Avoid issuing extra reads for wider vectors. */
    if (dimensions == SIMD_NARROW_DIMENSIONS) {
        for (size_t i = 0; i < degree; ++i) {
            const float *vector = vector_at(graph, neighbor_row(links, i));
            __builtin_prefetch(vector, 0, 1);
        }
    }
    const float *query = order->query;
    /* Every layer has at most BASE_DEGREE links. Compact in link order
     * so SIMD groups, tie handling and the scalar tail stay unchanged. */
    size_t rows[BASE_DEGREE];
    size_t count = 0;
    for (size_t i = 0; i < degree; ++i) {
        size_t row = neighbor_row(links, i);
        rows[count] = row;
        count += visit(search, row);
    }
#if VDB_X86_HNSW
    float estimates[BASE_DEGREE];
    if (dimensions == SIMD_NARROW_DIMENSIONS) {
        /* Request the remaining cache lines only for unvisited vectors. */
        for (size_t i = 0; i < count; ++i) {
            const float *v = graph->data->vectors + rows[i] * SIMD_NARROW_DIMENSIONS;
            __builtin_prefetch(v + 16, 0, 3);
            __builtin_prefetch(v + 32, 0, 3);
            __builtin_prefetch(v + 48, 0, 3);
            __builtin_prefetch(v + 64, 0, 3);
            __builtin_prefetch(v + 80, 0, 3);
        }
    }
    order->score(query, graph->data->vectors, dimensions, rows, count, estimates);
    for (size_t i = 0; i < count; ++i) {
        if (!offer_query_neighbor(search, list, ef, rows[i], estimates[i], order)) {
            return false;
        }
    }
#else
    const size_t *pending = rows;
    for (; count >= VDB_SIMD_BATCH; count -= VDB_SIMD_BATCH, pending += VDB_SIMD_BATCH) {
        float32x4_t estimates = vdb_simd_four_distances(
            query, vector_at(graph, pending[0]), vector_at(graph, pending[1]),
            vector_at(graph, pending[2]), vector_at(graph, pending[3]), dimensions);
        uint32_t rejected[VDB_SIMD_BATCH] = {0};
        size_t retained = list == NULL ? search->nearest.count : list->count;
        if (dimensions == SIMD_NARROW_DIMENSIONS && retained == ef) {
            /* The worst retained distance can only decrease as the batch
             * is admitted. A strict comparison keeps ties and nonfinite
             * estimates on the regular comparison path. */
            float upper = list == NULL
                ? search->nearest.items[0].bounds.upper
                : list->items[ef - 1].bounds.upper;
            float32x4_t margins = vfmaq_n_f32(vdupq_n_f32(bound_absolute), estimates, bound_relative);
            uint32x4_t worse = vcgtq_f32(vsubq_f32(estimates, margins), vdupq_n_f32(upper));
            if (vminvq_u32(worse) != 0) {
                continue;
            }
            vst1q_u32(rejected, worse);
        }
        float distances[VDB_SIMD_BATCH];
        vst1q_f32(distances, estimates);
        for (size_t j = 0; j < VDB_SIMD_BATCH; ++j) {
            if (!rejected[j] && !offer_query_neighbor(search, list, ef, pending[j], distances[j], order)) {
                return false;
            }
        }
    }
    for (size_t i = 0; i < count; ++i) {
        float estimate = vdb_simd_distance(query, vector_at(graph, pending[i]), dimensions);
        if (!offer_query_neighbor(search, list, ef, pending[i], estimate, order)) {
            return false;
        }
    }
#endif
    return true;
}

/* An evicted candidate ranks after the worst retained candidate, and
 * that cutoff can only improve. The heap walk would stop before expanding
 * it, so a short sorted list can serve as both frontier and result set. */
static size_t search_shortlist(const VdbGraph *graph, VdbSearchWorkspace *search, size_t entry,
                               size_t k, size_t ef, const uint32_t *tag,
                               const DistanceOrder *order, VdbHit *out)
{
    advance_visited(search);
    const float *query = order->query;
    size_t dimensions = graph->data->dimensions;
    Candidate initial = query_candidate(graph, query, entry, order);
    /* Keep the common case on the existing stack budget. Larger searches
     * reuse one bounded allocation per reader, even when ef changes. */
    ShortCandidate local[LOCAL_SHORTLIST];
    Shortlist list = {.items = local};
    if (ef > LOCAL_SHORTLIST) {
        if (search->shortlist == NULL) {
            search->shortlist = malloc(NARROW_SHORTLIST_LIMIT * sizeof(*search->shortlist));
            if (search->shortlist == NULL) return SIZE_MAX;
        }
        list.items = search->shortlist;
    }
    list.items[0] = (ShortCandidate){.row = (uint32_t)entry, .bounds = initial.bounds};
    list.count = 1;
    visit(search, entry);
    while (list.next < list.count) {
        ShortCandidate *current = &list.items[list.next++];
        current->expanded = true;
        /* Fetch the next unexpanded row while scoring this one. If a new
         * neighbor ranks ahead of it, shortlist_insert rewinds the cursor. */
        while (list.next < list.count && list.items[list.next].expanded) {
            ++list.next;
        }
        if (list.next < list.count) {
            size_t next = list.items[list.next].row;
            const uint32_t *next_links = neighbors_at(graph, next, 0, false).words;
            __builtin_prefetch(graph->nodes + next, 0, 1);
            __builtin_prefetch(next_links, 0, 1);
            __builtin_prefetch(next_links + BASE_DEGREE - 1, 0, 1);
        }
        size_t row = current->row;
        NeighborList links = neighbors_at(graph, row, 0, false);
        size_t degree = graph->nodes[row].degrees[0];
        bool scored = dimensions == SIMD_NARROW_DIMENSIONS
            ? score_query_neighbors(graph, search, ef, links, degree, SIMD_NARROW_DIMENSIONS, order, &list)
            : score_query_neighbors(graph, search, ef, links, degree, VDB_SIMD_DIMENSIONS, order, &list);
        if (!scored) {
            return SIZE_MAX;
        }
    }
    size_t found = 0;
    for (size_t i = 0; i < list.count && found < k; ++i) {
        size_t row = list.items[i].row;
        if (tag == NULL || graph->data->tags[row] == *tag) {
            out[found++] = (VdbHit){
                .id = graph->data->ids[row],
                .distance = vdb_distance(query, vector_at(graph, row), dimensions),
            };
        }
    }
    return found;
}
#endif

static bool search_layer(
    const VdbGraph *graph,
    VdbSearchWorkspace *search,
    const float *query,
    size_t entry,
    unsigned level,
    size_t ef,
    bool screen_distances,
    const DistanceOrder *order
)
{
    search->frontier.count = 0;
    search->nearest.count  = 0;
    advance_visited(search);

    Candidate start = query_candidate(graph, query, entry, order);
    visit(search, entry);
    if (!heap_push(&search->frontier, start, order, CLOSEST_FIRST) ||
        !heap_push(&search->nearest, start, order, FARTHEST_FIRST)) {
        return false;
    }

    size_t dimensions = graph->data->dimensions;
    size_t block_size = dimensions >= WIDE_DIMENSIONS ? WIDE_DISTANCE_BLOCK : DISTANCE_BLOCK;
    bool wide = wide_neighbors(graph->data->count);
    screen_distances = screen_distances && order == NULL && dimensions >= SCREEN_MIN_DIMENSIONS;
    /* A distance can only be pruned once the nearest heap is full. */
    double cutoff = screen_distances && ef == 1
        ? vdb_distance_cutoff(start.distance, dimensions) : FLT_MAX;
    while (search->frontier.count > 0) {
        Candidate current = heap_pop(&search->frontier, order, CLOSEST_FIRST);
        if (search->nearest.count == ef && search_closer(search->nearest.items[0], current, order)) {
            break;
        }

        NeighborList links = neighbors_at(graph, current.row, level, wide);
        size_t degree = graph->nodes[current.row].degrees[level];
#if VDB_HNSW_SIMD
        if (order != NULL) {
            bool scored = dimensions == SIMD_NARROW_DIMENSIONS
                ? score_query_neighbors(graph, search, ef, links, degree, SIMD_NARROW_DIMENSIONS,
                                        order, NULL)
                : score_query_neighbors(graph, search, ef, links, degree, VDB_SIMD_DIMENSIONS,
                                        order, NULL);
            if (!scored) {
                return false;
            }
            continue;
        }
#endif
        for (size_t i = 0; i < degree; ++i) {
            size_t row = neighbor_row(links, i);
            if (!visit(search, row)) {
                continue;
            }
            if (vdb_distance_exceeds_cutoff(query, vector_at(graph, row), dimensions,
                                            block_size, cutoff)) {
                continue;
            }
            Candidate next = candidate(graph, query, row);
            if (search->nearest.count == ef) {
                if (!closer(next, search->nearest.items[0])) {
                    continue;
                }
                (void)heap_pop(&search->nearest, NULL, FARTHEST_FIRST);
            }
            if (!heap_push(&search->frontier, next, NULL, CLOSEST_FIRST) ||
                !heap_push(&search->nearest, next, NULL, FARTHEST_FIRST)) {
                return false;
            }
            if (screen_distances && search->nearest.count == ef) {
                cutoff = vdb_distance_cutoff(search->nearest.items[0].distance, dimensions);
            }
        }
    }

    if (order == NULL) {
        qsort(search->nearest.items, search->nearest.count, sizeof(Candidate), rank_candidate);
    }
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
        entry = greedy_descent(graph, query, entry, level, false, NULL);
        --level;
    }

    for (;;) {
        if (!search_layer(graph, search, query, entry, level, EF_CONSTRUCTION, false, NULL)) {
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
    graph->base_links = calloc(count, BASE_DEGREE * width);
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
    graph->upper_links = calloc(upper_count, width);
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

/* A prefix restored in original log order has exactly the levels and
 * entry point of the same deterministic build stopped at first. */
bool vdb_graph_extend(VdbGraph *graph, size_t first)
{
    size_t count = graph->data->count;
    if (first >= count) return first == count;
    if (!first) {
        graph->top = graph->nodes[0].level;
        first = 1;
    }
    VdbSearchWorkspace search;
    if (!search_init(&search, count)) return false;
    for (size_t row = first; row < count; ++row) {
        if (!insert_node(graph, &search, row)) {
            search_free(&search);
            return false;
        }
    }
    search_free(&search);
    return true;
}

VdbGraph *vdb_graph_build(const VdbData *data)
{
    VdbGraph *graph = vdb_graph_allocate(data);
    if (graph != NULL && !vdb_graph_extend(graph, 0)) {
        vdb_graph_free(graph);
        return NULL;
    }
    return graph;
}

void vdb_graph_free(VdbGraph *graph)
{
    if (graph == NULL) {
        return;
    }
    if (!graph->mapped_nodes) free(graph->nodes);
    if (!graph->mapped_links) {
        free(graph->base_links);
        free(graph->upper_links);
    }
    free(graph);
}

#if VDB_HNSW_SIMD
static size_t score_query_hits(const VdbGraph *graph, const Heap *nearest, size_t k,
                              const uint32_t *tag, const DistanceOrder *order, VdbHit *out)
{
    /* Reuse the consumed prefix of the existing allocation for the top k. */
    Heap selected = *nearest;
    selected.count = 0;
    for (size_t i = 0; i < nearest->count; ++i) {
        Candidate hit = nearest->items[i];
        if (tag != NULL && graph->data->tags[hit.row] != *tag) {
            continue;
        }
        if (selected.count == k) {
            if (search_closer(hit, selected.items[0], order)) {
                heap_replace_root(&selected, hit, order, FARTHEST_FIRST);
            }
        } else if (!heap_push(&selected, hit, order, FARTHEST_FIRST)) {
            return SIZE_MAX;
        }
    }
    size_t found = selected.count;
    while (selected.count != 0) {
        Candidate hit = heap_pop(&selected, order, FARTHEST_FIRST);
        out[selected.count] = (VdbHit){
            .id = graph->data->ids[hit.row],
            .distance = vdb_distance(order->query, vector_at(graph, hit.row), graph->data->dimensions),
        };
    }
    return found;
}
#endif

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

#if VDB_HNSW_SIMD
    DistanceOrder distance_order = {.data = graph->data, .query = query};
    size_t dimensions = graph->data->dimensions;
    const DistanceOrder *order = dimensions == VDB_SIMD_DIMENSIONS || dimensions == SIMD_NARROW_DIMENSIONS
        ? &distance_order : NULL;
#if VDB_X86_HNSW
    if (order != NULL) {
        distance_order.score = select_x86_scorer();
        if (distance_order.score == NULL) {
            order = NULL;
        }
    }
#endif
#else
    const DistanceOrder *order = NULL;
#endif
    size_t entry = graph->entry;
    for (unsigned level = graph->top; level > 0; --level) {
        entry = greedy_descent(graph, query, entry, level, true, order);
    }
#if VDB_HNSW_SIMD
    size_t shortlist_limit = dimensions == SIMD_NARROW_DIMENSIONS
        ? NARROW_SHORTLIST_LIMIT : SHORTLIST_LIMIT;
    if (order != NULL && ef <= shortlist_limit && !wide_neighbors(count)) {
        return search_shortlist(graph, workspace, entry, k, ef, tag, order, out);
    }
#endif
    if (!search_layer(graph, workspace, query, entry, 0, ef, true, order)) {
        return SIZE_MAX;
    }
#if VDB_HNSW_SIMD
    if (order != NULL) {
        return score_query_hits(graph, &workspace->nearest, k, tag, order, out);
    }
#endif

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
