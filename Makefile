CC = clang
CPPFLAGS += -D_POSIX_C_SOURCE=200809L
CFLAGS ?= -O3
CHECKS = -std=c17 -Wall -Wextra -Wpedantic -Werror
LDLIBS += -lm
BUILD ?= build

SOURCES = src/main.c src/store.c src/search.c src/hnsw.c src/planner.c src/bench.c src/bench_real.c
BIN     = $(BUILD)/vector-db

.PHONY: all test
all: $(BIN)

$(BIN): $(SOURCES) src/vdb.h Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CHECKS) $(LDFLAGS) $(SOURCES) $(LDLIBS) -o $@

test: $(BIN)
	VECTOR_DB_BIN="$(abspath $(BIN))" python3 -B -m unittest discover -s tests -v
