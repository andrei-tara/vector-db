#ifndef VDB_BLINK_TEXT_H
#define VDB_BLINK_TEXT_H

#include "embed.h"

enum { VDB_BLINK_ROWS = 30000, VDB_BLINK_MAX_TOKENS = 8192 };

typedef struct {
    size_t begin;
    size_t end;
} VdbBlinkSpan;

typedef struct {
    char *bytes;
    VdbBlinkSpan *spans;
    size_t length;
    size_t capacity;
    char local[512];
} VdbBlinkText;

VdbEmbedStatus vdb_blink_normalize(VdbBlinkText *text, const char *input, bool track_spans,
                                   size_t max_scalars);
void vdb_blink_text_free(VdbBlinkText *text);
bool vdb_blink_punctuation(unsigned cp);

#endif
