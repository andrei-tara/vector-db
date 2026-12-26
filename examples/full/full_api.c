/* Run in a new directory. Creation is exclusive and leaves the files for inspection. */
#include "vector_db.h"
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>

#define CHECK(call) do {                                         \
    VdbStatus status = (call);                                   \
    if (status != VDB_OK) {                                      \
        fprintf(stderr, "%s: %s\n", #call, vdb_sdk_status_message(status)); \
        goto cleanup;                                            \
    }                                                            \
} while (0)

static int documents(void) {
    const char *path = "help.vdbcol";
    VdbCollection *docs = NULL;
    VdbDocumentResult *hits = NULL;
    VdbCompactionStats stats;
    uint32_t tag = 7;
    size_t count = 0;
    int result = EXIT_FAILURE;

    CHECK(vdb_collection_open(path, 128, &docs));
    CHECK(vdb_collection_set_auto_compaction(docs, 1024 * 1024));
    CHECK(vdb_collection_upsert(docs, 101, 7, "Old backup instructions."));
    CHECK(vdb_collection_upsert(docs, 102, 8, "Update your billing address."));
    CHECK(vdb_collection_upsert(docs, 101, 7, "Restore the database from a backup."));
    CHECK(vdb_collection_delete(docs, 102));
    CHECK(vdb_collection_compact(docs, &stats));
    printf("Bytes reclaimed: %" PRIu64 "\n", stats.before_bytes - stats.after_bytes);
    vdb_collection_close(docs);
    docs = NULL;

    /* Zero means reopen with the saved chunk size. */
    CHECK(vdb_collection_open(path, 0, &docs));
    CHECK(vdb_collection_search(docs, "restore", 1, &tag, &hits, &count));
    if (count != 1 || hits[0].id != 101) goto cleanup;
    printf("Document: %" PRIu64 " %s\n", hits[0].id, hits[0].passage);
    result = EXIT_SUCCESS;

cleanup:
    if (hits) vdb_collection_results_free(hits, count);
    if (docs) vdb_collection_close(docs);
    return result;
}

static int vectors(void) {
    const char *path = "items.vdb";
    const float first[] = {1, 2}, rows[] = {8, 9, 1, 3}, query[] = {1, 3};
    const uint64_t ids[] = {2, 3};
    const uint32_t tags[] = {7, 8}, tag = 7;
    VdbWriter *writer = NULL;
    VdbReader *reader = NULL;
    VdbInfo info;
    VdbResult hit, batch[2];
    size_t written[2];
    size_t count;
    int result = EXIT_FAILURE;

    CHECK(vdb_sdk_create(path, 2));
    CHECK(vdb_sdk_add(path, 1, tag, first, 2));
    CHECK(vdb_sdk_writer_open(path, &writer));
    CHECK(vdb_sdk_writer_add_batch(writer, ids, tags, rows, 2, 2));

    CHECK(vdb_sdk_inspect(path, &info));
    if (info.dimensions != 2 || info.records != 3) goto cleanup;

    /* ef = 0 for exact search. A null tag includes every row. */
    CHECK(vdb_sdk_open(path, 0, 0, &reader));
    CHECK(vdb_sdk_search_batch(reader, rows, 2, 2, 1, NULL, batch, written));
    if (written[0] != 1 || written[1] != 1 || batch[0].id != 2 || batch[1].id != 3) goto cleanup;
    CHECK(vdb_sdk_search(reader, query, 2, 1, NULL, &hit, &count));
    if (count != 1 || hit.id != 3) goto cleanup;
    printf("Closest: %" PRIu64 "\n", hit.id);
    CHECK(vdb_sdk_info(reader, &info));
    printf("Snapshot: %zu %zu\n", info.dimensions, info.records);
    CHECK(vdb_sdk_writer_add(writer, 4, tag, query, 2));
    CHECK(vdb_sdk_search(reader, query, 2, 1, &tag, &hit, &count));
    if (count != 1 || hit.id != 1) goto cleanup;
    CHECK(vdb_sdk_refresh(reader));
    CHECK(vdb_sdk_info(reader, &info));
    printf("After refresh: %zu\n", info.records);
    CHECK(vdb_sdk_search(reader, query, 2, 1, &tag, &hit, &count));
    if (count != 1 || hit.id != 4) goto cleanup;
    printf("Exact: %" PRIu64 " %g\n", hit.id, hit.squared_distance);
    vdb_sdk_close(reader);
    reader = NULL;

    CHECK(vdb_sdk_open(path, 32, 1, &reader));
    CHECK(vdb_sdk_search(reader, query, 2, 1, &tag, &hit, &count));
    if (count != 1 || hit.id != 4) goto cleanup;
    printf("HNSW: %" PRIu64 " %g\n", hit.id, hit.squared_distance);
    result = EXIT_SUCCESS;

cleanup:
    if (reader) vdb_sdk_close(reader);
    if (writer) vdb_sdk_writer_close(writer);
    return result;
}

int main(void) {
    if (vdb_sdk_abi_version() != VDB_SDK_ABI_VERSION) {
        fputs("Incompatible SDK version\n", stderr);
        return EXIT_FAILURE;
    }
    if (documents() != EXIT_SUCCESS) return EXIT_FAILURE;
    return vectors();
}
