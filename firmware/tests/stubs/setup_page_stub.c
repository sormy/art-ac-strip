// The firmware embeds main/setup.html under this name; the host build has no embedder.
const char SETUP_PAGE_STUB[] __asm__("_binary_setup_html_start") = "<!DOCTYPE html><title>setup</title>";
