/* Exercise the two locked ranges and buffer ownership without a large graph.
 * Include the implementation so the test can verify which path ran. */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "../src/store.c"
#include <unistd.h>

#define CHECK(condition) do { if (!(condition)) { \
    fprintf(stderr, "Check failed at line %d: %s\n", __LINE__, #condition); \
    goto done; \
} } while (0)

enum { WIDTH = 4095, ROWS = 1024 };

static bool flip(const char *path, long offset)
{
    FILE *file = fopen(path, "r+b");
    if (!file) return false;
    int c;
    bool ok = !fseek(file, offset, SEEK_SET) && (c = fgetc(file)) != EOF &&
              !fseek(file, offset, SEEK_SET) && fputc(c ^ 1, file) != EOF;
    return !fclose(file) && ok;
}

/* Replace the first tag with a valid frame, preserving the file length. */
static bool replace_tag(const char *path, const Crc32 *crc)
{
    unsigned char frame[FRAME_OVERHEAD + 4 * WIDTH];
    FILE *file = fopen(path, "r+b");
    if (!file) return false;
    bool ok = !fseek(file, HEADER_SIZE, SEEK_SET) && fread(frame, sizeof(frame), 1, file) == 1;
    if (ok) {
        vdb_pack_le(frame + 8, 4, 99);
        vdb_pack_le(frame + sizeof(frame) - 4, 4, checksum(crc, frame, sizeof(frame) - 4));
        ok = !fseek(file, HEADER_SIZE, SEEK_SET) && fwrite(frame, sizeof(frame), 1, file) == 1;
    }
    return !fclose(file) && ok;
}

static bool append(const char *path, uint64_t id)
{
    float v[WIDTH] = {0};
    v[0] = (float)id;
    VdbStore *writer = vdb_store_open(path, true);
    bool ok = writer && vdb_store_add(writer, id, 7, v);
    vdb_store_close(writer);
    return ok;
}

int main(void)
{
    char dir[] = "test-refresh-XXXXXX", path[64];
    if (!mkdtemp(dir)) return 1;
    snprintf(path, sizeof(path), "%s/log", dir);
    int result = 1;
    VdbStore *writer = NULL, *base = NULL, *first = NULL, *next = NULL, *branch = NULL, *serial = NULL;
    uint64_t ids[ROWS];
    float *vectors = calloc(ROWS * WIDTH, sizeof(float));
    for (size_t i = 0; i < ROWS; ++i) ids[i] = i + 1;
    CHECK(vectors && vdb_store_init(path, WIDTH));
    writer = vdb_store_open(path, true);
    CHECK(writer && vdb_store_add_batch(writer, ids, NULL, vectors, ROWS));
    vdb_store_close(writer);
    writer = NULL;
    base = vdb_store_snapshot(path, true);
    CHECK(base && append(path, ROWS + 1));
    VdbGrowth growth = {.previous = base, .limit = 8};
    first = vdb_store_snapshot_split(path, true, &growth);
    CHECK(first && growth.inherited && first->midpoint.size > 0 && first->rows);
    /* Equivalent to copying the verified prefix in vdb_graph_extend_copy. */
    memcpy(first->data.ids, base->data.ids, sizeof(ids));
    memcpy(first->data.tags, base->data.tags, ROWS * sizeof(uint32_t));
    memcpy(first->data.vectors, base->data.vectors, ROWS * WIDTH * sizeof(float));
    CHECK(append(path, ROWS + 2));
    growth.previous = first;
    long split = (long)first->midpoint.size;
    long offsets[] = {HEADER_SIZE + 12, split - 1, split, (long)first->end - 1};
    for (size_t i = 0; i < sizeof(offsets) / sizeof(*offsets); ++i) {
        CHECK(flip(path, offsets[i]));
        next = vdb_store_snapshot_split(path, true, &growth);
        CHECK(!next && first->rows->used == ROWS + 1);
        CHECK(flip(path, offsets[i]));
    }
    next = vdb_store_snapshot_split(path, true, &growth);
    CHECK(next && growth.inherited && next->rows == first->rows);
    CHECK(first->data.count == ROWS + 1 && next->data.count == ROWS + 2);
    serial = vdb_store_snapshot(path, true);
    CHECK(serial && serial->fingerprint == next->fingerprint);
    CHECK(!memcmp(next->data.ids, serial->data.ids, (ROWS + 2) * sizeof(uint64_t)));
    CHECK(!memcmp(next->data.tags, serial->data.tags, (ROWS + 2) * sizeof(uint32_t)));
    CHECK(!memcmp(next->data.vectors, serial->data.vectors, (ROWS + 2) * WIDTH * sizeof(float)));

    /* A builder pinned at first may lose a race. Never overlap its writes
     * with the tail already visible to next. */
    branch = vdb_store_snapshot_split(path, true, &growth);
    CHECK(branch && growth.inherited && branch->rows != next->rows);
    vdb_store_close(first);
    first = NULL;
    CHECK(append(path, ROWS + 3));
    growth.previous = next;
    CHECK(flip(path, (long)next->end + 12));
    CHECK(!vdb_store_snapshot_split(path, true, &growth));
    CHECK(flip(path, (long)next->end + 12));
    CHECK(next->data.vectors[(ROWS + 1) * WIDTH] == ROWS + 2);
    vdb_store_close(branch);
    branch = vdb_store_snapshot_split(path, true, &growth);
    CHECK(branch && growth.inherited && branch->rows != next->rows);
    CHECK(branch->data.ids[ROWS + 2] == ROWS + 3);
    vdb_store_close(branch);
    branch = NULL;
    CHECK(replace_tag(path, &next->crc32));
    branch = vdb_store_snapshot_split(path, true, &growth);
    CHECK(branch && !growth.inherited && !branch->rows);
    CHECK(branch->data.tags[0] == 99 && next->data.tags[0] == 0);
    result = 0;
done:
    vdb_store_close(serial);
    vdb_store_close(branch);
    vdb_store_close(next);
    vdb_store_close(first);
    vdb_store_close(base);
    vdb_store_close(writer);
    free(vectors);
    unlink(path);
    rmdir(dir);
    return result;
}
