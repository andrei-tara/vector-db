#include "vdb.h"
#include "distance_screen.h"

#include <string.h>

enum { DISTANCE_BLOCK = 64 };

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

static size_t rank_row(const VdbData *data, const float *query, size_t row,
                       size_t k, VdbHit *out, size_t found, double *cutoff)
{
    size_t dimensions = data->dimensions;
    const float *vector = data->vectors + row * dimensions;
    if (vdb_distance_exceeds_cutoff(query, vector, dimensions, DISTANCE_BLOCK, *cutoff)) {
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
        *cutoff = vdb_distance_cutoff(out[k - 1].distance, dimensions);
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
