#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Well-formed UTF-8 (shortest forms, no surrogates, ≤ U+10FFFF) with no C0/C1 controls, DEL, or
// Unicode format (Cf) characters: text that shows as what it is.
bool utf8_is_printable(const uint8_t *s, size_t len);
