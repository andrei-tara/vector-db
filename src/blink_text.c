#include "blink_text.h"
#include "text_utf8.h"

#include <stdlib.h>
#include <string.h>

typedef struct {
    unsigned first;
    unsigned last;
} BlinkRange;

typedef struct {
    unsigned cp;
    uint16_t offset;
    uint8_t length;
} BlinkMapping;

#include "blink_unicode.inc"

static bool in_ranges(unsigned cp, const BlinkRange *ranges, size_t count)
{
    size_t begin = 0, end = count;
    while (begin < end) {
        size_t range = begin + (end - begin) / 2;
        if (cp > ranges[range].last) {
            begin = range + 1;
        } else {
            end = range;
        }
    }
    return begin < count && cp >= ranges[begin].first;
}

static const BlinkMapping *mapping(unsigned cp)
{
    size_t begin = 0, end = sizeof(blink_mappings) / sizeof(*blink_mappings);
    while (begin < end) {
        size_t row = begin + (end - begin) / 2;
        if (blink_mappings[row].cp < cp) {
            begin = row + 1;
        } else {
            end = row;
        }
    }
    return begin < sizeof(blink_mappings) / sizeof(*blink_mappings) && blink_mappings[begin].cp == cp
        ? &blink_mappings[begin] : NULL;
}

bool vdb_blink_punctuation(unsigned cp)
{
    return in_ranges(cp, blink_punctuation, sizeof(blink_punctuation) / sizeof(*blink_punctuation));
}

static bool chinese(unsigned cp)
{
    return (cp >= 0x3400 && cp <= 0x4dbf) || (cp >= 0x4e00 && cp <= 0x9fff) ||
           (cp >= 0xf900 && cp <= 0xfaff) || (cp >= 0x20000 && cp <= 0x2a6df) ||
           (cp >= 0x2a700 && cp <= 0x2b73f) || (cp >= 0x2b740 && cp <= 0x2b81f) ||
           (cp >= 0x2b920 && cp <= 0x2ceaf) || (cp >= 0x2f800 && cp <= 0x2fa1f);
}

static void encode_jamo(unsigned char *bytes, unsigned cp)
{
    bytes[0] = (unsigned char)(0xe0 | (cp >> 12));
    bytes[1] = (unsigned char)(0x80 | ((cp >> 6) & 0x3f));
    bytes[2] = (unsigned char)(0x80 | (cp & 0x3f));
}

static size_t decompose_hangul(unsigned char *bytes, unsigned cp)
{
    unsigned index = cp - 0xac00;
    unsigned tail = index % 28;
    encode_jamo(bytes, 0x1100 + index / 588);
    encode_jamo(bytes + 3, 0x1161 + (index % 588) / 28);
    if (tail != 0) {
        encode_jamo(bytes + 6, 0x11a7 + tail);
    }
    return tail == 0 ? 6 : 9;
}

static bool grow(VdbBlinkText *text, size_t length)
{
    if (length >= SIZE_MAX - text->length) {
        return false;
    }
    size_t required = text->length + length + 1;
    if (required <= text->capacity) {
        return true;
    }
    size_t capacity = text->capacity <= SIZE_MAX / 2 ? text->capacity * 2 : required;
    if (capacity < required) {
        capacity = required;
    }
    if (text->spans != NULL) {
        if (capacity > SIZE_MAX / sizeof(*text->spans)) {
            return false;
        }
        VdbBlinkSpan *spans = realloc(text->spans, capacity * sizeof(*spans));
        if (spans == NULL) {
            return false;
        }
        text->spans = spans;
    }
    if (text->bytes == text->local) {
        char *bytes = malloc(capacity);
        if (bytes == NULL) {
            return false;
        }
        memcpy(bytes, text->local, text->length);
        text->bytes = bytes;
    } else {
        char *bytes = realloc(text->bytes, capacity);
        if (bytes == NULL) {
            return false;
        }
        text->bytes = bytes;
    }
    text->capacity = capacity;
    return true;
}

static bool append(VdbBlinkText *text, const void *bytes, size_t length, VdbBlinkSpan span)
{
    if (!grow(text, length)) {
        return false;
    }
    memcpy(text->bytes + text->length, bytes, length);
    if (text->spans != NULL) {
        for (size_t i = 0; i < length; ++i) {
            text->spans[text->length + i] = span;
        }
    }
    text->length += length;
    return true;
}

static bool normalize_unicode(VdbBlinkText *text, const char *input, unsigned cp, size_t width,
                              VdbBlinkSpan span)
{
    if (in_ranges(cp, blink_removed, sizeof(blink_removed) / sizeof(*blink_removed))) {
        return true;
    }
    if (in_ranges(cp, blink_spaces, sizeof(blink_spaces) / sizeof(*blink_spaces))) {
        return append(text, " ", 1, span);
    }
    const BlinkMapping *entry = mapping(cp);
    if (entry != NULL) {
        return append(text, blink_mapped_bytes + entry->offset, entry->length, span);
    }
    if (chinese(cp)) {
        return append(text, " ", 1, span) && append(text, input, width, span) && append(text, " ", 1, span);
    }
    if (cp >= 0xac00 && cp <= 0xd7a3) {
        unsigned char bytes[9];
        size_t length = decompose_hangul(bytes, cp);
        return append(text, bytes, length, span);
    }
    return append(text, input, width, span);
}

VdbEmbedStatus vdb_blink_normalize(VdbBlinkText *text, const char *input, bool track_spans,
                                   size_t max_scalars)
{
    text->bytes = text->local;
    text->spans = track_spans ? malloc(sizeof(text->local) * sizeof(*text->spans)) : NULL;
    text->capacity = sizeof(text->local);
    text->length = 0;
    if (track_spans && text->spans == NULL) {
        return VDB_EMBED_NO_MEMORY;
    }

    const char *cursor = input;
    for (size_t count = 0; *cursor != '\0' && count < max_scalars; ++count) {
        size_t begin = (size_t)(cursor - input);
        if (*cursor == '[' && max_scalars - count >= 5 && strncmp(cursor, "[UNK]", 5) == 0) {
            if (!append(text, " [UNK] ", 7, (VdbBlinkSpan){begin, begin + 5})) {
                return VDB_EMBED_NO_MEMORY;
            }
            cursor += 5;
            count += 4;
            continue;
        }
        unsigned ch = (unsigned char)*cursor;
        if (ch < 0x80) {
            VdbBlinkSpan span = {begin, begin + 1};
            ++cursor;
            if (ch == '\t' || ch == '\n' || ch == '\r') {
                ch = ' ';
            } else if (ch < 0x20 || ch == 0x7f) {
                continue;
            } else if (ch >= 'A' && ch <= 'Z') {
                ch += 'a' - 'A';
            }
            unsigned char byte = (unsigned char)ch;
            if (!append(text, &byte, 1, span)) {
                return VDB_EMBED_NO_MEMORY;
            }
        } else {
            unsigned cp;
            size_t width = vdb_read_scalar(cursor, &cp);
            if (width == 0) {
                return VDB_EMBED_INVALID_UTF8;
            }
            if (!normalize_unicode(text, cursor, cp, width, (VdbBlinkSpan){begin, begin + width})) {
                return VDB_EMBED_NO_MEMORY;
            }
            cursor += width;
        }
    }
    text->bytes[text->length] = '\0';
    return VDB_EMBED_OK;
}

void vdb_blink_text_free(VdbBlinkText *text)
{
    if (text->bytes != text->local) {
        free(text->bytes);
    }
    free(text->spans);
}
