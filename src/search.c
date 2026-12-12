#include "vdb.h"

#include <float.h>
#include <string.h>

enum { DISTANCE_LANES = 16, DISTANCE_BLOCK = 64 };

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

/* Screen a prefix using independent float32 accumulators that the compiler
 * can vectorize. All terms are nonnegative, so later axes can only increase
 * the distance. Surviving rows use the original double-precision sum. */
static bool exceeds_cutoff(const float *query, const float *vector,
                           size_t dimensions, double cutoff)
{
    float sums[DISTANCE_LANES] = {0};
    size_t end = dimensions - dimensions % DISTANCE_BLOCK;
    for (size_t block = 0; block < end; block += DISTANCE_BLOCK) {
        for (size_t offset = block; offset < block + DISTANCE_BLOCK; offset += DISTANCE_LANES) {
            for (size_t lane = 0; lane < DISTANCE_LANES; ++lane) {
                float delta = query[offset + lane] - vector[offset + lane];
                sums[lane] += delta * delta;
            }
        }
        float partial = 0.0f;
        for (size_t lane = 0; lane < DISTANCE_LANES; ++lane) {
            partial += sums[lane];
        }
        if (partial > cutoff) {
            return true;
        }
    }
    return false;
}

static size_t rank_row(const VdbData *data, const float *query, size_t row,
                       size_t k, VdbHit *out, size_t found, double *cutoff)
{
    size_t dimensions = data->dimensions;
    const float *vector = data->vectors + row * dimensions;
    /* An overflowing float32 prefix is safe to reject below this limit. */
    if (*cutoff < (double)FLT_MAX / 2.0 && exceeds_cutoff(query, vector, dimensions, *cutoff)) {
        return found;
    }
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
        /* Each term has a subtraction and a square. Allow for their
         * roundoff, both accumulation orders, and float32 underflow. */
        double axes = (double)dimensions;
        *cutoff = out[k - 1].distance * (1.0 + 4.0 * FLT_EPSILON * axes)
                + 2.0 * FLT_MIN * axes;
    }
    return found;
}

size_t vdb_exact(const VdbData *data, const float *query, size_t k,
                 const uint32_t *tag, VdbHit *out)
{
    size_t found = 0;
    if (k == 0) {
        return 0;
    }

    double cutoff = FLT_MAX;
    for (size_t row = 0; row < data->count; ++row) {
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
