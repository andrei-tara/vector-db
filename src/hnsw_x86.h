#ifndef VDB_HNSW_X86_H
#define VDB_HNSW_X86_H

/* Keep the rest of the SDK at the baseline ISA. The compiler's feature
 * checks include OS support for saving the extended register state. */
#if defined(__x86_64__) && (defined(__GNUC__) || defined(__clang__)) && !defined(_MSC_VER)
#define VDB_X86_HNSW 1
#include <immintrin.h>
#include <stddef.h>

typedef void (*VdbScoreRows)(const float *query, const float *base, size_t dimensions,
                             const size_t *rows, size_t count, float *out);

/* Only called for 96 and 256 dimensions. Both are multiples of 32.
 * Dispatch once per neighborhood and keep independent FMA chains. */
__attribute__((target("avx2,fma")))
static void score_avx2(const float *query, const float *base, size_t dimensions,
                       const size_t *rows, size_t count, float *out)
{
    for (size_t r = 0; r < count; ++r) {
        const float *v = base + rows[r] * dimensions;
        __m256 a = _mm256_setzero_ps(), b = a;
        for (size_t i = 0; i < dimensions; i += 16) {
            __m256 x = _mm256_sub_ps(_mm256_loadu_ps(query + i), _mm256_loadu_ps(v + i));
            __m256 y = _mm256_sub_ps(_mm256_loadu_ps(query + i + 8), _mm256_loadu_ps(v + i + 8));
            a = _mm256_fmadd_ps(x, x, a);
            b = _mm256_fmadd_ps(y, y, b);
        }
        __m256 sum = _mm256_add_ps(a, b);
        __m128 halves = _mm_add_ps(_mm256_castps256_ps128(sum), _mm256_extractf128_ps(sum, 1));
        __m128 pairs = _mm_add_ps(halves, _mm_movehl_ps(halves, halves));
        out[r] = _mm_cvtss_f32(_mm_add_ss(pairs, _mm_shuffle_ps(pairs, pairs, 0x55)));
    }
}

__attribute__((target("avx512f")))
static void score_avx512(const float *query, const float *base, size_t dimensions,
                         const size_t *rows, size_t count, float *out)
{
    /* DEEP-96 fits in six registers. Reuse the query across neighbors
     * and preserve the alternating FMA chains and reduction order. */
    if (dimensions == 96 && count != 0) {
        const __m512 q0 = _mm512_loadu_ps(query);
        const __m512 q1 = _mm512_loadu_ps(query + 16);
        const __m512 q2 = _mm512_loadu_ps(query + 32);
        const __m512 q3 = _mm512_loadu_ps(query + 48);
        const __m512 q4 = _mm512_loadu_ps(query + 64);
        const __m512 q5 = _mm512_loadu_ps(query + 80);
        for (size_t r = 0; r < count; ++r) {
            const float *v = base + rows[r] * 96;
            __m512 x0 = _mm512_sub_ps(q0, _mm512_loadu_ps(v));
            __m512 x1 = _mm512_sub_ps(q1, _mm512_loadu_ps(v + 16));
            __m512 x2 = _mm512_sub_ps(q2, _mm512_loadu_ps(v + 32));
            __m512 x3 = _mm512_sub_ps(q3, _mm512_loadu_ps(v + 48));
            __m512 x4 = _mm512_sub_ps(q4, _mm512_loadu_ps(v + 64));
            __m512 x5 = _mm512_sub_ps(q5, _mm512_loadu_ps(v + 80));
            __m512 a = _mm512_fmadd_ps(x0, x0, _mm512_setzero_ps());
            __m512 b = _mm512_fmadd_ps(x1, x1, _mm512_setzero_ps());
            a = _mm512_fmadd_ps(x2, x2, a);
            b = _mm512_fmadd_ps(x3, x3, b);
            a = _mm512_fmadd_ps(x4, x4, a);
            b = _mm512_fmadd_ps(x5, x5, b);
            out[r] = _mm512_reduce_add_ps(_mm512_add_ps(a, b));
        }
        return;
    }

    for (size_t r = 0; r < count; ++r) {
        const float *v = base + rows[r] * dimensions;
        __m512 a = _mm512_setzero_ps(), b = a;
        for (size_t i = 0; i < dimensions; i += 32) {
            __m512 x = _mm512_sub_ps(_mm512_loadu_ps(query + i), _mm512_loadu_ps(v + i));
            __m512 y = _mm512_sub_ps(_mm512_loadu_ps(query + i + 16), _mm512_loadu_ps(v + i + 16));
            a = _mm512_fmadd_ps(x, x, a);
            b = _mm512_fmadd_ps(y, y, b);
        }
        out[r] = _mm512_reduce_add_ps(_mm512_add_ps(a, b));
    }
}

static VdbScoreRows select_x86_scorer(void)
{
    if (__builtin_cpu_supports("avx512f")) {
        return score_avx512;
    }
    if (__builtin_cpu_supports("avx2") && __builtin_cpu_supports("fma")) {
        return score_avx2;
    }
    return NULL;
}
#else
#define VDB_X86_HNSW 0
#endif
#endif
