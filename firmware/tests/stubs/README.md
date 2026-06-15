# Host-test stubs

Headers here re-use the IDF/SDK header guards so they shadow the real header when
`tests/stubs/` is first on the include path. Tests then link against `stubs.c`
for the storage of every `extern` global the stubs expose.

Pattern is from `lego-etron-nrf52840/tests/stubs/`.
