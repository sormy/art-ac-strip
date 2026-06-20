.DEFAULT_GOAL := help
.NOTPARALLEL:                # serialise goals on cmdline — no -j2 race on .build/
.PHONY: help bootstrap debug release build flash monitor openocd erase clean test test-coverage-check coverage coverage-open ota

# Run from firmware/. VS Code tasks set cwd; from a shell use `cd firmware && make ...`.

ROOT := $(CURDIR)

# ESP-IDF + RISC-V toolchain location. Prefer this project's own .toolchain (from
# `make bootstrap`); otherwise fall back to a sibling project's in the same monorepo,
# used read-only, so a fresh checkout builds without re-downloading ~5 GB. A toolchain
# counts only if it has the bootstrap's gcc symlink (a bare/partial dir is skipped).
# Override with `make TOOLCHAIN=/abs/path <target>`.
TOOLCHAIN ?= $(patsubst %/bin/riscv32-esp-elf-gcc,%,$(firstword \
  $(wildcard $(ROOT)/.toolchain/bin/riscv32-esp-elf-gcc) \
  $(wildcard $(ROOT)/../../*/firmware/.toolchain/bin/riscv32-esp-elf-gcc)))
ifeq ($(strip $(TOOLCHAIN)),)
TOOLCHAIN := $(ROOT)/.toolchain
endif
IDF_PATH := $(TOOLCHAIN)/esp-idf
IDF_TOOLS_PATH := $(TOOLCHAIN)/tools

# Profile is debug unless `release` is on the command line.
PROFILE ?= debug
ifneq (,$(filter release,$(MAKECMDGOALS)))
PROFILE := release
endif

BUILD_DIR := .build/$(PROFILE)
# Append EXTRA_SDKCFG=<file> to override config (e.g. a security mode) without touching the
# committed defaults. Use a distinct BUILD_DIR per override — idf caches sdkconfig per build dir.
SDKCFG := sdkconfig.defaults;sdkconfig.defaults.$(PROFILE)$(if $(EXTRA_SDKCFG),;$(EXTRA_SDKCFG))

GCOVR := $(ROOT)/.toolchain/venv/bin/gcovr
# Apple Clang's coverage data needs `llvm-cov gcov`; on Linux, gcc's `gcov` works.
GCOV_EXEC ?= $(shell command -v llvm-cov >/dev/null 2>&1 && echo "llvm-cov gcov" || echo "gcov")

# Coverage thresholds (percentages). Lower if there's a justified reason.
COV_LINE_MIN   := 95
COV_BRANCH_MIN := 85

# Modules excluded from "every module has a test" check (one per line).
TEST_EXEMPT := app.c

define idf
	@export IDF_SKIP_CHECK_SUBMODULES=1; IDF_TOOLS_PATH=$(IDF_TOOLS_PATH) . $(IDF_PATH)/export.sh >/dev/null && $(1)
endef

bootstrap: ## install pinned ESP-IDF + tools into .toolchain/
	@scripts/bootstrap.sh

debug:   ## profile modifier (default)
	@:
release: ## profile modifier
	@:

build: ## build firmware (`release build` for release)
	@echo ">>> build $(PROFILE) → $(BUILD_DIR)"
	$(call idf,idf.py -B $(BUILD_DIR) -D SDKCONFIG=$(BUILD_DIR)/sdkconfig -D SDKCONFIG_DEFAULTS="$(SDKCFG)" build)

flash: ## flash to XIAO over USB-Serial-JTAG (builds if stale)
	@echo ">>> flash $(PROFILE) → $(BUILD_DIR)"
	$(call idf,idf.py -B $(BUILD_DIR) -D SDKCONFIG=$(BUILD_DIR)/sdkconfig -D SDKCONFIG_DEFAULTS="$(SDKCFG)" flash)

monitor: ## open serial monitor (Ctrl-] to exit)
	@echo ">>> monitor $(PROFILE) → $(BUILD_DIR)"
	$(call idf,idf.py -B $(BUILD_DIR) monitor)

menuconfig: ## interactive config (edits BUILD_DIR/sdkconfig, not the committed defaults)
	$(call idf,idf.py -B $(BUILD_DIR) -D SDKCONFIG=$(BUILD_DIR)/sdkconfig -D SDKCONFIG_DEFAULTS="$(SDKCFG)" menuconfig)

openocd: ## start openocd against PROFILE's build dir
	@echo ">>> openocd $(PROFILE) → $(BUILD_DIR)"
	$(call idf,idf.py -B $(BUILD_DIR) openocd)

erase: ## erase flash
	$(call idf,idf.py -B $(BUILD_DIR) erase-flash)

# OTA always pushes a release image; a per-mode build dir keeps EXTRA_SDKCFG overrides from
# colliding in idf's per-dir sdkconfig cache.
OTA_DIR := .build/release$(if $(EXTRA_SDKCFG),-$(notdir $(EXTRA_SDKCFG)))
OTA_CFG := sdkconfig.defaults;sdkconfig.defaults.release$(if $(EXTRA_SDKCFG),;$(EXTRA_SDKCFG))
ota: ## build release + push it over BLE via the cli (ADDRESS=, EXTRA_SDKCFG= for a non-default mode)
	@echo ">>> ota: build release → push over BLE"
	$(call idf,idf.py -B $(OTA_DIR) -D SDKCONFIG=$(OTA_DIR)/sdkconfig -D SDKCONFIG_DEFAULTS="$(OTA_CFG)" build)
	@cd ../cli && uv run art-ac-strip $(if $(ADDRESS),-a $(ADDRESS),) ota $(ROOT)/$(OTA_DIR)/art-ac-strip.bin

clean: ## remove build outputs
	@rm -rf .build sdkconfig sdkconfig.old

test: ## run host unit tests
	@find .build/host -name '*.gcda' -delete 2>/dev/null || true
	@cmake -S tests -B .build/host -DCMAKE_BUILD_TYPE=Debug
	@cmake --build .build/host
	@cd .build/host && ctest --output-on-failure

test-coverage-check: ## fail if any main/*.c has no test (exempt: $(TEST_EXEMPT))
	@all=$$(ls main/*.c | xargs -n1 basename); \
	covered=$$(grep -oE '\.\./main/[a-z0-9_]+\.c' tests/CMakeLists.txt | xargs -n1 basename | sort -u); \
	missing=""; \
	for f in $$all; do \
	  echo "$(TEST_EXEMPT)" | tr ' ' '\n' | grep -qx "$$f" && continue; \
	  echo "$$covered" | grep -qx "$$f" || missing="$$missing $$f"; \
	done; \
	if [ -n "$$missing" ]; then echo "no test for:$$missing" >&2; exit 1; fi

coverage: test-coverage-check test ## run tests + line/branch threshold + HTML report
	@mkdir -p .build/host/coverage_html
	@$(GCOVR) -r . --filter 'main/' --exclude 'tests/' .build/host \
		--gcov-executable "$(GCOV_EXEC)" \
		--gcov-ignore-errors=no_working_dir_found \
		--print-summary \
		--fail-under-line $(COV_LINE_MIN) \
		--fail-under-branch $(COV_BRANCH_MIN) \
		--html-details .build/host/coverage_html/coverage.html
	@echo "coverage HTML: firmware/.build/host/coverage_html/coverage.html"

coverage-open: ## open the last coverage HTML report (run `make coverage` first)
	@test -f .build/host/coverage_html/coverage.html || { echo "no report — run 'make coverage' first" >&2; exit 1; }
	@command -v open >/dev/null 2>&1 && open .build/host/coverage_html/coverage.html || xdg-open .build/host/coverage_html/coverage.html

help: ## list targets
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
