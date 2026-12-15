# Host-test stubs

These headers reuse the IDF/SDK header guards, so with `tests/stubs/` first on the include path they
shadow the real headers. Tests link against `stubs.c`, which holds every `extern` global the stubs
expose.
