#include "vdb.h"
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

static size_t rank_distance(const VdbData *data, const float *query, size_t row,
                            size_t k, VdbHit *out, size_t found, double *cutoff)
{
    size_t dimensions = data->dimensions;
    const float *vector = data->vectors + row * dimensions;
    VdbHit hit = {
        .id       = data->ids[row],
        .distance = vdb_distance(query, vector, dimensions),
    };
    if (found == k && !better(hit, out[k - 1])) {
        return found;
    }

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
    if (found == k && dimensions >= DISTANCE_BLOCK) {
        *cutoff = vdb_distance_cutoff(out[k - 1].distance, dimensions);
    }
    return found;
}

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
        /* The final 32 coordinates are only needed when the prefix can still
         * beat the cutoff. Rank survivors with the ordered double distance. */
        enum { PREFIX = 224, D = VDB_SIMD_DIMENSIONS };
        for (; data->count - row >= VDB_SIMD_BATCH; row += VDB_SIMD_BATCH) {
            if (cutoff >= (double)FLT_MAX / 2.0) {
                for (size_t i = 0; i < VDB_SIMD_BATCH; ++i) {
                    found = rank_distance(data, query, row + i, k, out, found, &cutoff);
                }
                continue;
            }
            const float *base = data->vectors + row * D;
            float32x4_t estimates = vdb_simd_four_distances(query, base, base + D,
                                                            base + 2 * D, base + 3 * D, PREFIX);
            if (vminvq_f32(estimates) > (float)cutoff) {
                continue;
            }
            float prefix[VDB_SIMD_BATCH];
            vst1q_f32(prefix, estimates);
            for (size_t i = 0; i < VDB_SIMD_BATCH; ++i) {
                if (prefix[i] > cutoff) {
                    continue;
                }
                float tail = vdb_simd_distance(query + PREFIX, base + i * D + PREFIX, D - PREFIX);
                if (prefix[i] + tail <= cutoff) {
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
