// Minimal test harness. Write `static void test_*(void)` functions; run them
// via TT_RUN inside TT_MAIN(...). Counters are extern globals defined by
// TT_MAIN, so multi-TU tests share the same count.
#pragma once
#include <stdio.h>

extern int _tt_fail;
extern int _tt_run;

#define TT_ASSERT(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "  FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        _tt_fail++; return; \
    } \
} while (0)

#define TT_ASSERT_EQ(a, b) do { \
    long _a = (long)(a), _b = (long)(b); \
    if (_a != _b) { \
        fprintf(stderr, "  FAIL %s:%d: %s == %s (got %ld vs %ld)\n", \
            __FILE__, __LINE__, #a, #b, _a, _b); \
        _tt_fail++; return; \
    } \
} while (0)

#define TT_RUN(fn) do { _tt_run++; printf("  RUN  %s\n", #fn); fn(); } while (0)

#define TT_MAIN(body) \
    int _tt_fail = 0; \
    int _tt_run  = 0; \
    int main(void) { \
        body; \
        printf("%d/%d passed\n", _tt_run - _tt_fail, _tt_run); \
        return _tt_fail ? 1 : 0; \
    }
