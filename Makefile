CC = cc
CPPFLAGS += -D_POSIX_C_SOURCE=200809L -D_FILE_OFFSET_BITS=64
CFLAGS ?= -O3
CHECKS = -std=c17 -Wall -Wextra -Wpedantic -Werror
LDLIBS += -lm -pthread
BUILD ?= build

ENGINE_SOURCES = src/store.c src/store_file_posix.c src/log_hash.c src/platform.c src/search.c src/hnsw.c src/graph_cache.c src/graph_layout.c src/planner.c
ENGINE_HEADERS = src/vdb.h src/store_file.h src/log_hash.h src/platform.h src/encoding.h src/hnsw_internal.h src/hnsw_x86.h src/distance_screen.h
DOCUMENT_SOURCES = src/embed.c src/blink_text.c src/doc_search.c src/doc_index.c
DOCUMENT_HEADERS = src/embed.h src/blink_text.h src/blink_unicode.inc src/text_utf8.h src/doc_search.h
SOURCES = src/main.c $(ENGINE_SOURCES) src/bench.c src/bench_real.c $(DOCUMENT_SOURCES) src/bench_chunks.c
HEADERS = $(ENGINE_HEADERS) $(DOCUMENT_HEADERS)
BIN     = $(BUILD)/vector-db

.PHONY: all test benchmark-lib benchmark-shared-faiss benchmark-doc-lib
all: $(BIN)

$(BIN): $(SOURCES) $(HEADERS) Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CHECKS) $(LDFLAGS) $(SOURCES) $(LDLIBS) -o $@

$(BUILD)/test-document-search: tests/test_document_search.c src/search.c $(HEADERS) Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CHECKS) $(LDFLAGS) -Isrc tests/test_document_search.c src/search.c $(LDLIBS) -o $@

test: $(BIN) $(BUILD)/test-document-search
	$(BUILD)/test-document-search
	VECTOR_DB_BIN="$(abspath $(BIN))" python3 -B -m unittest discover -s tests -v

benchmark-lib: $(BUILD)/libvdb-benchmark.so
benchmark-shared-faiss: $(BUILD)/libvdb-shared-faiss.so
benchmark-doc-lib: $(BUILD)/libvdb-doc-benchmark.so

$(BUILD)/libvdb-benchmark.so: $(ENGINE_SOURCES) $(HEADERS) Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CHECKS) $(LDFLAGS) -fPIC -shared $(ENGINE_SOURCES) $(LDLIBS) -o $@

$(BUILD)/libvdb-doc-benchmark.so: $(ENGINE_SOURCES) $(DOCUMENT_SOURCES) $(HEADERS) Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CHECKS) $(LDFLAGS) -fPIC -shared $(ENGINE_SOURCES) $(DOCUMENT_SOURCES) $(LDLIBS) -o $@

$(BUILD)/libvdb-shared-faiss.so: $(ENGINE_SOURCES) $(HEADERS) tools/benchmark_faiss_graph.c Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CHECKS) $(LDFLAGS) -Isrc -fPIC -shared $(ENGINE_SOURCES) tools/benchmark_faiss_graph.c $(LDLIBS) -o $@
