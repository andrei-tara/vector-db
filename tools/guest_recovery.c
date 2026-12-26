/* Run only in the disposable guest created by vm_recovery.py. */
#define _GNU_SOURCE
#include "vector_db.h"
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

#define REQUIRE(test) do { if (!(test)) { \
    printf("FAIL line=%d errno=%d\n", __LINE__, errno); exit(1); } } while (0)
enum { DIM = 96, FIRST = 256, LARGE = 8192 };
static const char *database = "/mnt/test.vdb";
static float vectors[LARGE][DIM];
static uint64_t ids[LARGE];
static uint32_t tags[LARGE];

static void prepare(unsigned start, unsigned n) {
    for (unsigned i = 0; i < n; ++i) {
        ids[i] = start + i;
        tags[i] = ids[i] % 29;
        for (unsigned j = 0; j < DIM; ++j) vectors[i][j] = (float)(ids[i] * DIM + j);
    }
}

static int append(unsigned start, unsigned n) {
    prepare(start, n);
    VdbWriter *writer = NULL;
    REQUIRE(vdb_sdk_writer_open(database, &writer) == VDB_OK);
    int rc = vdb_sdk_writer_add_batch(writer, ids, tags, &vectors[0][0], n, DIM);
    vdb_sdk_writer_close(writer);
    return rc;
}

static unsigned verify(unsigned lower, unsigned upper) {
    VdbReader *reader = NULL;
    VdbInfo info;
    REQUIRE(vdb_sdk_open(database, 0, 0, &reader) == VDB_OK);
    REQUIRE(vdb_sdk_info(reader, &info) == VDB_OK);
    REQUIRE(info.dimensions == DIM && info.records >= lower && info.records <= upper);
    FILE *f = fopen(database, "rb");
    REQUIRE(f && fseek(f, 16, SEEK_SET) == 0);
    for (unsigned i = 1; i <= info.records; ++i) {
        unsigned char frame[400];
        prepare(i, 1);
        REQUIRE(fread(frame, 1, sizeof(frame), f) == sizeof(frame));
        REQUIRE(!memcmp(frame, ids, 8) && !memcmp(frame+8, tags, 4));
        REQUIRE(!memcmp(frame+12, vectors, DIM * 4));
    }
    unsigned char partial[400];
    size_t tail = fread(partial, 1, sizeof(partial), f);
    REQUIRE(!ferror(f) && tail < 400 && fclose(f) == 0);
    prepare(info.records, 1);
    VdbResult hit;
    size_t count = 0;
    REQUIRE(vdb_sdk_search(reader, vectors[0], DIM, 1, NULL, &hit, &count) == VDB_OK);
    REQUIRE(count == 1 && hit.id == info.records && hit.squared_distance == 0);
    vdb_sdk_close(reader);
    printf("VERIFIED rows=%zu tail=%zu\n", info.records, tail);
    return (unsigned)info.records;
}

static void exhaust(int cut) {
    struct statvfs fs;
    REQUIRE(statvfs("/mnt", &fs) == 0 && fs.f_blocks * fs.f_frsize <= 64ULL * 1024 * 1024);
    int fd = open("/mnt/reservation", O_CREAT | O_EXCL | O_RDWR, 0600);
    REQUIRE(fd >= 0);
    off_t used = 0;
    for (off_t chunk = 1048576; chunk >= 4096; chunk /= 16) {
        int rc;
        while ((rc = posix_fallocate(fd, used, chunk)) == 0) used += chunk;
        REQUIRE(rc == ENOSPC);
    }
    REQUIRE(fsync(fd) == 0 && close(fd) == 0);
    REQUIRE(statvfs("/mnt", &fs) == 0);
    printf("ENOSPC free=%lu\n", (unsigned long)(fs.f_bfree * fs.f_frsize));
    REQUIRE(fs.f_bfree * fs.f_frsize < 1048576);
    REQUIRE(append(FIRST+1, LARGE) == VDB_WRITE_FAILED);
    if (cut) {
        /* Model a background writeback that persists the failed append's partial tail. */
        int log = open(database, O_RDWR);
        REQUIRE(log >= 0 && fsync(log) == 0 && syncfs(log) == 0 && close(log) == 0);
        puts("CUT_FULL");
        for (;;) pause();
    }
    REQUIRE(unlink("/mnt/reservation") == 0);
    unsigned rows = verify(FIRST, FIRST+LARGE-1);
    REQUIRE(append(1, 1) != VDB_OK);
    REQUIRE(append(rows+1, FIRST+LARGE-rows) == VDB_OK);
    verify(FIRST+LARGE, FIRST+LARGE);
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    REQUIRE(argc == 2 && getpid() != 1 && access("/vdb-guest-only", F_OK) == 0);
    if (!strcmp(argv[1], "resume")) {
        REQUIRE(unlink("/mnt/reservation") == 0);
        unsigned n = verify(FIRST, FIRST+LARGE-1);
        REQUIRE(append(1, 1) != VDB_OK);
        REQUIRE(append(n+1, FIRST+LARGE-n) == VDB_OK);
        verify(FIRST+LARGE, FIRST+LARGE);
        puts("REPAIRED");
    } else if (!strcmp(argv[1], "recover")) {
        unsigned n = verify(FIRST, FIRST+LARGE);
        REQUIRE(append(1, 1) != VDB_OK);
        REQUIRE(append(n+1, 1) == VDB_OK);
        verify(n+1, n+1);
        puts("RECOVERED");
    } else {
        REQUIRE(vdb_sdk_create(database, DIM) == VDB_OK);
        REQUIRE(append(1, FIRST) == VDB_OK);
        puts("ACK 256");
        if (!strcmp(argv[1], "space") || !strcmp(argv[1], "full")) {
            exhaust(!strcmp(argv[1], "full"));
            puts("SPACE_OK");
        } else if (!strcmp(argv[1], "during")) {
            puts("ARM");
            REQUIRE(getchar() != EOF);
            REQUIRE(append(FIRST+1, LARGE) == VDB_OK);
            puts("UNEXPECTED_ACK");
        } else {
            REQUIRE(!strcmp(argv[1], "after"));
            REQUIRE(append(FIRST+1, LARGE) == VDB_OK);
            puts("ACK 8448");
        }
    }
    for (;;) pause();
}
