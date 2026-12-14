#ifndef VDB_DISTANCE_SCREEN_H
#define VDB_DISTANCE_SCREEN_H

#include <float.h>
#include <stdbool.h>
#include <stddef.h>

#if defined(__aarch64__) && defined(__ARM_NEON)
#include <arm_neon.h>
#define VDB_ARM64_DISTANCE_SIMD 1
#else
#define VDB_ARM64_DISTANCE_SIMD 0
#endif

enum { VDB_SIMD_DIMENSIONS = 256, VDB_SIMD_BATCH = 4 };

#if VDB_ARM64_DISTANCE_SIMD
/* Length is a multiple of 16. Independent accumulators keep the reduction
 * off the critical path until the whole prefix has been read. */
static inline float vdb_simd_distance(const float *query, const float *vector, size_t length)
{
    float32x4_t sum0 = vdupq_n_f32(0.0f), sum1 = sum0, sum2 = sum0, sum3 = sum0;
    for (size_t i = 0; i < length; i += 16) {
        float32x4_t d0 = vsubq_f32(vld1q_f32(query + i), vld1q_f32(vector + i));
        float32x4_t d1 = vsubq_f32(vld1q_f32(query + i + 4), vld1q_f32(vector + i + 4));
        float32x4_t d2 = vsubq_f32(vld1q_f32(query + i + 8), vld1q_f32(vector + i + 8));
        float32x4_t d3 = vsubq_f32(vld1q_f32(query + i + 12), vld1q_f32(vector + i + 12));
        sum0 = vfmaq_f32(sum0, d0, d0);
        sum1 = vfmaq_f32(sum1, d1, d1);
        sum2 = vfmaq_f32(sum2, d2, d2);
        sum3 = vfmaq_f32(sum3, d3, d3);
    }
    return vaddvq_f32(vaddq_f32(vaddq_f32(sum0, sum2), vaddq_f32(sum1, sum3)));
}

/* Load each query coordinate once for four rows. Length is a multiple of 8. */
static inline float32x4_t vdb_simd_four_distances(const float *query, const float *a,
                                                 const float *b, const float *c,
                                                 const float *d, size_t length)
{
    float32x4_t a0 = vdupq_n_f32(0.0f), a1 = a0;
    float32x4_t b0 = a0, b1 = a0, c0 = a0, c1 = a0, d0 = a0, d1 = a0;
#if defined(__clang__)
#pragma clang loop unroll_count(4)
#endif
    for (size_t i = 0; i < length; i += 8) {
        float32x4_t q0 = vld1q_f32(query + i);
        float32x4_t q1 = vld1q_f32(query + i + 4);
        float32x4_t x0 = vsubq_f32(q0, vld1q_f32(a + i));
        float32x4_t x1 = vsubq_f32(q1, vld1q_f32(a + i + 4));
        a0 = vfmaq_f32(a0, x0, x0);
        a1 = vfmaq_f32(a1, x1, x1);
        x0 = vsubq_f32(q0, vld1q_f32(b + i));
        x1 = vsubq_f32(q1, vld1q_f32(b + i + 4));
        b0 = vfmaq_f32(b0, x0, x0);
        b1 = vfmaq_f32(b1, x1, x1);
        x0 = vsubq_f32(q0, vld1q_f32(c + i));
        x1 = vsubq_f32(q1, vld1q_f32(c + i + 4));
        c0 = vfmaq_f32(c0, x0, x0);
        c1 = vfmaq_f32(c1, x1, x1);
        x0 = vsubq_f32(q0, vld1q_f32(d + i));
        x1 = vsubq_f32(q1, vld1q_f32(d + i + 4));
        d0 = vfmaq_f32(d0, x0, x0);
        d1 = vfmaq_f32(d1, x1, x1);
    }
    float32x4_t ab = vpaddq_f32(vaddq_f32(a0, a1), vaddq_f32(b0, b1));
    float32x4_t cd = vpaddq_f32(vaddq_f32(c0, c1), vaddq_f32(d0, d1));
    return vpaddq_f32(ab, cd);
}
#endif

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
    for (size_t block = 0; dimensions - block >= block_size; block += block_size) {
        for (size_t offset = block; offset < block + block_size; offset += LANES) {
            for (size_t lane = 0; lane < LANES; ++lane) {
                float delta = query[offset + lane] - vector[offset + lane];
                sums[lane] += delta * delta;
            }
        }
        /* Reduce in a tree so one scalar addition does not depend on all
         * previous additions. Keep the original lanes for the next block. */
        float pairs[LANES / 2];
        for (size_t lane = 0; lane < LANES / 2; ++lane) {
            pairs[lane] = sums[lane] + sums[lane + LANES / 2];
        }
        float even = (pairs[0] + pairs[2]) + (pairs[4] + pairs[6]);
        float odd = (pairs[1] + pairs[3]) + (pairs[5] + pairs[7]);
        float partial = even + odd;
        if (partial > cutoff) {
            return true;
        }
    }
    return false;
}

#endif
