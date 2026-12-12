CC = cc
CPPFLAGS += -D_POSIX_C_SOURCE=200809L -D_FILE_OFFSET_BITS=64
CFLAGS ?= -O3
CHECKS = -std=c17 -Wall -Wextra -Wpedantic -Werror
LDLIBS += -lm
BUILD ?= build

SOURCES = src/main.c src/store.c src/store_file_posix.c src/log_hash.c src/platform.c src/search.c src/hnsw.c src/graph_cache.c src/planner.c src/bench.c src/bench_real.c
BIN     = $(BUILD)/vector-db

.PHONY: all test benchmark-lib
all: $(BIN)

$(BIN): $(SOURCES) src/vdb.h src/store_file.h src/log_hash.h src/platform.h src/encoding.h src/hnsw_internal.h Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CHECKS) $(LDFLAGS) $(SOURCES) $(LDLIBS) -o $@

test: $(BIN)
	VECTOR_DB_BIN="$(abspath $(BIN))" python3 -B -m unittest discover -s tests -v

benchmark-lib: $(BUILD)/libvdb-benchmark.so

$(BUILD)/libvdb-benchmark.so: src/search.c src/hnsw.c src/vdb.h src/hnsw_internal.h Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CHECKS) $(LDFLAGS) -fPIC -shared src/search.c src/hnsw.c $(LDLIBS) -o $@
