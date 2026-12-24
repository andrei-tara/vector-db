#include "doc_search.h"
#include "distance_screen.h"

#include <string.h>

enum { DISTANCE_BLOCK = 64, WIDE_DISTANCE_BLOCK = 128, WIDE_DIMENSIONS = 256 };

double vdb_distance(const float *left, const float *right, size_t dimensions)
{
    double distance = 0.0;
    for (size_t axis = 0; axis < dimensions; ++axis) {
        double delta = (double)left[axis] - right[axis];
        distance += delta * delta;
    }
    return distance;
}

static bool better(VdbHit left, VdbHit right)
{
    return left.distance < right.distance ||
           (left.distance == right.distance && left.id < right.id);
}

static size_t insert_hit(VdbHit hit, size_t k, VdbHit *out, size_t found)
{
    size_t position = found < k ? found++ : k - 1;
    while (position > 0 && better(hit, out[position - 1])) {
        --position;
    }
    size_t displaced = found - position - 1;
    if (displaced > 0) {
        memmove(out + position + 1, out + position,
                displaced * sizeof(*out));
    }
    out[position] = hit;
    return found;
}

static size_t rank_distance(const VdbData *data, const float *query, size_t row,
                            size_t k, VdbHit *out, size_t found, double *cutoff)
{
    size_t dimensions = data->dimensions;
    VdbHit hit = {
        .id = data->ids[row],
        .distance = vdb_distance(query, data->vectors + row * dimensions, dimensions),
    };
    if (found == k && !better(hit, out[k - 1])) {
        return found;
    }
    found = insert_hit(hit, k, out, found);
    if (found == k && dimensions >= DISTANCE_BLOCK) {
        *cutoff = vdb_distance_cutoff(out[k - 1].distance, dimensions);
    }
    return found;
}

#if VDB_ARM64_DISTANCE_SIMD
enum { SIMD_PREFIX = 224 };

/* The final 32 coordinates are only useful for prefixes that can beat the
 * cutoff. Return the four prefix distances only if at least one can win. */
static inline bool screen_four(const float *query, const float *base, double cutoff, float *prefix)
{
    enum { D = VDB_SIMD_DIMENSIONS };
    float32x4_t estimates = vdb_simd_four_distances(query, base, base + D,
                                                    base + 2 * D, base + 3 * D, SIMD_PREFIX);
    if (vminvq_f32(estimates) > (float)cutoff) {
        return false;
    }
    vst1q_f32(prefix, estimates);
    return true;
}

static inline bool within_cutoff(const float *query, const float *vector, float prefix, double cutoff)
{
    return prefix <= cutoff && prefix + vdb_simd_distance(query + SIMD_PREFIX, vector + SIMD_PREFIX,
                                                         VDB_SIMD_DIMENSIONS - SIMD_PREFIX) <= cutoff;
}
#endif

static size_t rank_row(const VdbData *data, const float *query, size_t row,
                       size_t k, VdbHit *out, size_t found, double *cutoff)
{
    size_t dimensions = data->dimensions;
    size_t block_size = dimensions >= WIDE_DIMENSIONS ? WIDE_DISTANCE_BLOCK : DISTANCE_BLOCK;
    const float *vector = data->vectors + row * dimensions;
    if (vdb_distance_exceeds_cutoff(query, vector, dimensions, block_size, *cutoff)) {
        return found;
    }
    return rank_distance(data, query, row, k, out, found, cutoff);
}

size_t vdb_exact(const VdbData *data, const float *query, size_t k,
                 const uint32_t *tag, VdbHit *out)
{
    size_t found = 0;
    if (k == 0) {
        return 0;
    }

    double cutoff = FLT_MAX;
    size_t row = 0;
#if VDB_ARM64_DISTANCE_SIMD
    if (tag == NULL && data->dimensions == VDB_SIMD_DIMENSIONS) {
        enum { D = VDB_SIMD_DIMENSIONS };
        for (; data->count - row >= VDB_SIMD_BATCH; row += VDB_SIMD_BATCH) {
            if (cutoff >= (double)FLT_MAX / 2.0) {
                for (size_t i = 0; i < VDB_SIMD_BATCH; ++i) {
                    found = rank_distance(data, query, row + i, k, out, found, &cutoff);
                }
                continue;
            }
            const float *base = data->vectors + row * D;
            float prefix[VDB_SIMD_BATCH];
            if (!screen_four(query, base, cutoff, prefix)) {
                continue;
            }
            for (size_t i = 0; i < VDB_SIMD_BATCH; ++i) {
                if (within_cutoff(query, base + i * D, prefix[i], cutoff)) {
                    found = rank_distance(data, query, row + i, k, out, found, &cutoff);
                }
            }
        }
    }
#endif
    for (; row < data->count; ++row) {
        if (tag != NULL && data->tags[row] != *tag) {
            continue;
        }
        found = rank_row(data, query, row, k, out, found, &cutoff);
    }
    return found;
}

/* Visit each block of vectors for all queries while it is still in cache.
 * Maintain the same per-query row order, tie breaking and double scoring. */
void vdb_exact_batch(const VdbData *data, const float *queries, size_t count, size_t k,
                     const uint32_t *tag, VdbHit *hits, size_t *written)
{
#if VDB_ARM64_DISTANCE_SIMD
    if (!tag && data->dimensions == VDB_SIMD_DIMENSIONS) {
        for (size_t q = 0; q < count; ++q)
            written[q] = vdb_exact(data, queries + q * data->dimensions, k, NULL, hits + q * k);
        return;
    }
#endif
    double cutoffs[VDB_BATCH_QUERIES];
    for (size_t q = 0; q < count; ++q) {
        written[q] = 0;
        cutoffs[q] = FLT_MAX;
    }
    const size_t block = 32768 / (sizeof(float) * data->dimensions);
    for (size_t first = 0; first < data->count;) {
        size_t end = data->count - first < block ? data->count : first + block;
        for (size_t q = 0; q < count; ++q) {
            const float *query = queries + q * data->dimensions;
            size_t found = written[q];
            for (size_t row = first; row < end; ++row) {
                if (tag && data->tags[row] != *tag) continue;
                found = rank_row(data, query, row, k, hits + q * k, found, &cutoffs[q]);
            }
            written[q] = found;
        }
        first = end;
    }
}

typedef struct {
    VdbHit *hits;
    size_t k;
    size_t found;
    size_t document;
    VdbHit best;
    double cutoff;
} DocumentRanking;

static void finish_document(DocumentRanking *ranking, size_t dimensions)
{
    if (ranking->best.id == 0 || (ranking->found == ranking->k &&
        !better(ranking->best, ranking->hits[ranking->k - 1]))) {
        return;
    }
    ranking->found = insert_hit(ranking->best, ranking->k, ranking->hits, ranking->found);
    if (ranking->found == ranking->k) {
        ranking->cutoff = vdb_distance_cutoff(ranking->hits[ranking->k - 1].distance, dimensions);
    }
}

static void rank_passage(const VdbDocumentIndex *index, const float *query, size_t row,
                         DocumentRanking *ranking)
{
    const VdbData *data = &index->vectors;
    size_t document = index->passages[row].document;
    VdbHit hit = {
        .id = data->ids[row],
        .distance = vdb_distance(query, data->vectors + row * data->dimensions, data->dimensions),
    };
    /* All passages from a document are contiguous. Once a candidate from a
     * new document survives screening, the previous winner can be committed. */
    if (document != ranking->document) {
        finish_document(ranking, data->dimensions);
        ranking->document = document;
        ranking->best = hit;
    } else if (better(hit, ranking->best)) {
        ranking->best = hit;
    }
}

size_t vdb_document_search(const VdbDocumentIndex *index, const float *query, size_t k, VdbHit *hits)
{
    if (k == 0) {
        return 0;
    }
    const VdbData *data = &index->vectors;
    DocumentRanking ranking = {.hits = hits, .k = k, .document = SIZE_MAX, .cutoff = FLT_MAX};
    size_t row = 0;
#if VDB_ARM64_DISTANCE_SIMD
    if (data->dimensions == VDB_SIMD_DIMENSIONS) {
        enum { D = VDB_SIMD_DIMENSIONS };
        for (; data->count - row >= VDB_SIMD_BATCH; row += VDB_SIMD_BATCH) {
            if (ranking.cutoff >= (double)FLT_MAX / 2.0) {
                for (size_t i = 0; i < VDB_SIMD_BATCH; ++i) {
                    rank_passage(index, query, row + i, &ranking);
                }
                continue;
            }
            const float *base = data->vectors + row * D;
            float prefix[VDB_SIMD_BATCH];
            if (!screen_four(query, base, ranking.cutoff, prefix)) {
                continue;
            }
            for (size_t i = 0; i < VDB_SIMD_BATCH; ++i) {
                if (within_cutoff(query, base + i * D, prefix[i], ranking.cutoff)) {
                    rank_passage(index, query, row + i, &ranking);
                }
            }
        }
    }
#endif
    size_t block_size = data->dimensions >= WIDE_DIMENSIONS ? WIDE_DISTANCE_BLOCK : DISTANCE_BLOCK;
    for (; row < data->count; ++row) {
        const float *vector = data->vectors + row * data->dimensions;
        if (!vdb_distance_exceeds_cutoff(query, vector, data->dimensions, block_size, ranking.cutoff)) {
            rank_passage(index, query, row, &ranking);
        }
    }
    finish_document(&ranking, data->dimensions);
    return ranking.found;
}

size_t vdb_exact_rows(const VdbData *data, const float *query, size_t k,
                      const size_t *rows, size_t eligible, VdbHit *out)
{
    size_t found = 0;
    if (k == 0) {
        return 0;
    }

    double cutoff = FLT_MAX;
    for (size_t index = 0; index < eligible; ++index) {
        found = rank_row(data, query, rows[index], k, out, found, &cutoff);
    }
    return found;
}
