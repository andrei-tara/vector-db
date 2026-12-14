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

typedef struct VdbDocumentPayload VdbDocumentPayload;

typedef struct {
    VdbDocumentIndex index;
    VdbDocument *documents;
    char *text;
    VdbDocumentPayload *payload;
} VdbSavedDocumentIndex;

char *vdb_read_text(const char *path);
bool vdb_document_index_build(VdbDocumentIndex *index, const VdbEmbedding *model,
                              const VdbDocument *documents, size_t count, size_t limit);
void vdb_document_index_free(VdbDocumentIndex *index);
bool vdb_document_index_save(const char *path, const VdbDocumentIndex *index,
                             const VdbDocument *documents, uint64_t fingerprint);
/* Keep calls on each saved index sequential. Reads cache validated vectors and text. */
bool vdb_saved_document_index_open(VdbSavedDocumentIndex *saved, const char *path,
                                  uint64_t fingerprint);
void vdb_saved_document_index_close(VdbSavedDocumentIndex *saved);
bool vdb_saved_document_load_vectors(VdbSavedDocumentIndex *saved);
bool vdb_saved_document_load_text(VdbSavedDocumentIndex *saved, size_t document);

/* Passages are grouped by document. Hits refer to one-based passage IDs and
 * contain at most one passage per document. */
size_t vdb_document_search(const VdbDocumentIndex *index, const float *query, size_t k, VdbHit *hits);
size_t vdb_saved_document_search(VdbSavedDocumentIndex *saved, const float *query, size_t k, VdbHit *hits);

int vdb_search_documents(const char *directory, size_t k, size_t limit, const char *query,
                         char *const *paths, size_t count);
int vdb_index_documents(const char *path, const char *directory, size_t limit,
                        char *const *paths, size_t count);
bool vdb_search_saved_documents(VdbSavedDocumentIndex *saved, const VdbEmbedding *model,
                                size_t k, const char *query);
int vdb_benchmark_chunks(const char *directory, const char *documents_path,
                         const char *queries_path, const char *qrels_path,
                         const size_t *limits, size_t limit_count);

#endif
