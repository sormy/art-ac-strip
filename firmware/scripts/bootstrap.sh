#!/usr/bin/env bash
# Idempotent: installs pinned ESP-IDF + Python venv into .toolchain/.
# Host prerequisites must be installed by the user (see README).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TC="$ROOT/.toolchain"

# --- pinned versions (edit here to upgrade) ---
IDF_VERSION="v6.1.1"
PYTHON_VERSION="3.14"
PYTHON_DEPS=(
    "gcovr~=8.9"
)

# --- IDF submodules to check out (esp32c3 + NimBLE; skips other-chip BT blobs, OpenThread, BLE-mesh) ---
IDF_SUBMODULES=(
    components/mbedtls/mbedtls
    components/esp_phy/lib
    components/esp_wifi/lib
    components/esp_coex/lib
    components/lwip/lwip
    components/heap/tlsf
    components/spiffs/spiffs
    components/protobuf-c/protobuf-c
    components/unity/unity
    components/cmock/CMock
    components/bootloader/subproject/components/micro-ecc/micro-ecc
    components/bt/host/nimble/nimble
    components/bt/controller/lib_esp32c3_family
)

mkdir -p "$TC/bin"

# --- locate python$PYTHON_VERSION (brew keg-only path or PATH) ---
find_python() {
    local p
    for p in "/opt/homebrew/opt/python@$PYTHON_VERSION/bin/python$PYTHON_VERSION" \
             "/usr/local/opt/python@$PYTHON_VERSION/bin/python$PYTHON_VERSION"; do
        [[ -x "$p" ]] && { echo "$p"; return; }
    done
    command -v "python$PYTHON_VERSION" 2>/dev/null
}

# --- host tools (presence-only check; user installs these themselves) ---
MISSING=()
for tool in cmake ninja git; do
    command -v "$tool" >/dev/null 2>&1 || MISSING+=("$tool")
done
PYTHON_BIN=$(find_python || true)
[[ -n "$PYTHON_BIN" ]] || MISSING+=("python$PYTHON_VERSION")
if [[ ${#MISSING[@]} -gt 0 ]]; then
    echo "ERROR: missing host tools: ${MISSING[*]}" >&2
    echo "" >&2
    echo "Install on macOS (requires Homebrew):" >&2
    echo "  brew install cmake ninja git python@$PYTHON_VERSION" >&2
    echo "" >&2
    echo "Install on Linux (Debian/Ubuntu):" >&2
    echo "  apt install cmake ninja-build git python$PYTHON_VERSION" >&2
    exit 1
fi
ln -sf "$PYTHON_BIN" "$TC/bin/python3"

# --- Python venv + project deps (pip is idempotent on re-run) ---
[[ -x "$TC/venv/bin/python$PYTHON_VERSION" ]] || { rm -rf "$TC/venv"; "$PYTHON_BIN" -m venv "$TC/venv"; }   # new, or the pin moved
"$TC/venv/bin/pip" install --quiet --upgrade pip "${PYTHON_DEPS[@]}"

installed_idf() { git -C "$TC/esp-idf" describe --tags --exact-match 2>/dev/null || true; }

# --- fast path: skip the slow IDF install when the pinned version is in place ---
if [[ -f "$TC/esp-idf/export.sh" \
      && -x "$TC/bin/riscv32-esp-elf-gcc" \
      && -x "$TC/bin/riscv32-esp-elf-gdb" \
      && "$(installed_idf)" == "$IDF_VERSION" ]]; then
    echo "toolchain ready"
    exit 0
fi

# --- ESP-IDF clone (recover from partial clone) ---
if [[ -d "$TC/esp-idf" ]] && ! git -C "$TC/esp-idf" rev-parse --verify HEAD >/dev/null 2>&1; then
    rm -rf "$TC/esp-idf"
fi
if [[ ! -d "$TC/esp-idf" ]]; then
    git clone -b "$IDF_VERSION" --depth 1 \
        https://github.com/espressif/esp-idf.git "$TC/esp-idf"
elif [[ "$(installed_idf)" != "$IDF_VERSION" ]]; then   # the pin moved: upgrade in place
    git -C "$TC/esp-idf" fetch --depth 1 origin tag "$IDF_VERSION"
    git -C "$TC/esp-idf" checkout "$IDF_VERSION"
fi
# --- ESP-IDF submodules (only the listed set; idempotent) ---
git -C "$TC/esp-idf" submodule update --init --recursive "${IDF_SUBMODULES[@]}"

# --- ESP-IDF tools (esp32c3 only) ---
export IDF_TOOLS_PATH="$TC/tools" PATH="$TC/bin:$PATH"   # install.sh takes python3 from PATH: the pinned one
"$TC/esp-idf/install.sh" esp32c3

# --- riscv gcc/gdb symlinks (accept symlinks too) ---
GCC=$(find "$TC/tools" -name riscv32-esp-elf-gcc \( -type f -o -type l \) -print -quit 2>/dev/null || true)
GDB=$(find "$TC/tools" -name riscv32-esp-elf-gdb \( -type f -o -type l \) -print -quit 2>/dev/null || true)
[[ -n "$GCC" && -n "$GDB" ]] || { echo "ERROR: gcc/gdb not located under $TC/tools" >&2; exit 1; }
ln -sf "$GCC" "$TC/bin/riscv32-esp-elf-gcc"
ln -sf "$GDB" "$TC/bin/riscv32-esp-elf-gdb"

echo "done: ESP-IDF $IDF_VERSION"
