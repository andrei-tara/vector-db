#include "doc_search.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

enum { ROWS = 19, DIMENSIONS = VDB_TEXT_DIMENSIONS };

static bool expect(const VdbDocumentIndex *index, const float *query, size_t k,
                   const VdbHit *expected, size_t count)
{
    VdbHit hits[ROWS];
    size_t found = vdb_document_search(index, query, k, hits);
    if (found != count) {
        fprintf(stderr, "Expected %zu document hits for k=%zu, got %zu.\n", count, k, found);
        return false;
    }
    for (size_t i = 0; i < count; ++i) {
        if (hits[i].id != expected[i].id || hits[i].distance != expected[i].distance) {
            fprintf(stderr, "Rank %zu for k=%zu: expected %" PRIu64 " at %.17g, got %" PRIu64 " at %.17g.\n",
                    i, k, expected[i].id, expected[i].distance, hits[i].id, hits[i].distance);
            return false;
        }
    }
    return true;
}

int main(void)
{
    size_t documents[ROWS] = {0, 0, 0, 0, 2, 2, 2, 3, 3, 3, 3, 3, 3, 3, 6, 6, 6, 6, 7};
    float last_axis[ROWS] = {5, -3, 3, 8, 6, 5, 5, 6, 4, -1, 1, 2, 3, 4, 6, 6, 7, 8, 1};
    float vectors[ROWS * DIMENSIONS] = {0}, query[DIMENSIONS] = {0};
    uint64_t ids[ROWS];
    VdbPassage passages[ROWS];
    for (size_t row = 0; row < ROWS; ++row) {
        ids[row] = (uint64_t)row + 1;
        passages[row] = (VdbPassage){.document = documents[row]};
        vectors[row * DIMENSIONS + DIMENSIONS - 1] = last_axis[row];
    }
    vectors[15 * DIMENSIONS] = 100.0f;
    VdbDocumentIndex index = {
        .vectors = {.dimensions = DIMENSIONS, .count = ROWS, .ids = ids, .vectors = vectors},
        .passages = passages, .document_count = 10,
    };

    /* Ties within and across documents, absent document IDs, and a winner
     * in the scalar tail after several complete four-row batches. */
    const VdbHit expected[] = {{10, 1}, {19, 1}, {2, 9}, {6, 25}, {15, 36}};
    if (!expect(&index, query, 0, NULL, 0) || !expect(&index, query, 1, expected, 1) ||
        !expect(&index, query, 3, expected, 3) || !expect(&index, query, ROWS, expected, 5)) {
        return 1;
    }
    memset(vectors, 0, sizeof(vectors));
    const VdbHit ties[] = {{1, 0}, {5, 0}, {8, 0}, {15, 0}, {19, 0}};
    if (!expect(&index, query, 4, ties, 4) || !expect(&index, query, ROWS, ties, 5)) {
        return 1;
    }
    index.vectors.count = 0;
    return expect(&index, query, 4, NULL, 0) ? 0 : 1;
}
