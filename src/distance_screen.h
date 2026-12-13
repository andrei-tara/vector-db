#ifndef VDB_DISTANCE_SCREEN_H
#define VDB_DISTANCE_SCREEN_H

#include <float.h>
#include <stdbool.h>
#include <stddef.h>

/* Allow for float32 subtraction, squaring, accumulation, and underflow. */
static inline double vdb_distance_cutoff(double distance, size_t dimensions)
{
    double axes = (double)dimensions;
    return distance * (1.0 + 4.0 * FLT_EPSILON * axes) + 2.0 * FLT_MIN * axes;
}

/* Check nonnegative squared L2 terms in blocks, using independent float32
 * lanes for vectorization. Callers score survivors using the ordered double
 * sum. The strict comparison keeps candidates that could tie. */
static inline bool vdb_distance_exceeds_cutoff(const float *query, const float *vector,
                                               size_t dimensions, size_t block_size,
                                               double cutoff)
{
    /* An overflowing float32 prefix is safe to reject below this limit. */
    if (cutoff >= (double)FLT_MAX / 2.0) {
        return false;
    }

    enum { LANES = 16 };
    float sums[LANES] = {0};
    size_t end = dimensions - dimensions % block_size;
    for (size_t block = 0; block < end; block += block_size) {
        for (size_t offset = block; offset < block + block_size; offset += LANES) {
            for (size_t lane = 0; lane < LANES; ++lane) {
                float delta = query[offset + lane] - vector[offset + lane];
                sums[lane] += delta * delta;
            }
        }
        float partial = 0.0f;
        for (size_t lane = 0; lane < LANES; ++lane) {
            partial += sums[lane];
        }
        if (partial > cutoff) {
            return true;
        }
    }
    return false;
}

#endif
