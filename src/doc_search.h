#ifndef VDB_DOC_SEARCH_H
#define VDB_DOC_SEARCH_H

#include "embed.h"
#include "vdb.h"

typedef struct {
    const char *source;
    const char *text;
} VdbDocument;

typedef struct {
    size_t document;
    size_t begin;
    size_t end;
} VdbPassage;

typedef struct {
    VdbData vectors;
    VdbPassage *passages;
    size_t document_count;
    size_t capacity;
} VdbDocumentIndex;

char *vdb_read_text(const char *path);
bool vdb_document_index_build(VdbDocumentIndex *index, const VdbEmbedding *model,
                              const VdbDocument *documents, size_t count, size_t limit);
void vdb_document_index_free(VdbDocumentIndex *index);

/* Hits refer to one-based passage IDs. Each document appears at most once. */
size_t vdb_document_search(const VdbDocumentIndex *index, const float *query, size_t k, VdbHit *hits);

int vdb_search_documents(const char *directory, size_t k, size_t limit, const char *query,
                         char *const *paths, size_t count);
int vdb_benchmark_chunks(const char *directory, const char *documents_path,
                         const char *queries_path, const char *qrels_path,
                         const size_t *limits, size_t limit_count);

#endif
