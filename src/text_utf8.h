#ifndef VDB_TEXT_UTF8_H
#define VDB_TEXT_UTF8_H

#include <stddef.h>

/* Return the width of the UTF-8 scalar, or zero for malformed input. */
static inline size_t vdb_read_scalar(const char *text, unsigned *scalar)
{
    unsigned first = (unsigned char)text[0];
    if (first < 0x80) {
        *scalar = first;
        return 1;
    }
    if (first < 0xc2 || first > 0xf4) {
        return 0;
    }
    size_t width = first < 0xe0 ? 2 : first < 0xf0 ? 3 : 4;
    unsigned value = first & (0x7fu >> width);
    for (size_t i = 1; i < width; ++i) {
        unsigned next = (unsigned char)text[i];
        if ((next & 0xc0) != 0x80) {
            return 0;
        }
        value = (value << 6) | (next & 0x3f);
    }
    if ((width == 3 && value < 0x800) || (width == 4 && value < 0x10000) ||
        (value >= 0xd800 && value <= 0xdfff) || value > 0x10ffff) {
        return 0;
    }
    *scalar = value;
    return width;
}

#endif
