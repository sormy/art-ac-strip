.DEFAULT_GOAL := help
.NOTPARALLEL:                # serialise goals on cmdline — no -j2 race on .build/
.PHONY: help bootstrap debug release build flash boot monitor openocd erase clean test test-coverage-check coverage coverage-open ota image factory variants
# ESP-IDF's export.sh needs bash; Debian and Ubuntu's /bin/sh is dash.
SHELL := /bin/bash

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

# The build variant, one setting per axis, default first; each other value layers its
# sdkconfig.<axis>-<value>.
TRANSPORTS := ble-wifi ble wifi
BLE_AUTHS  := bonded open hmac
WIFI_AUTHS := open hmac
BOARDS     := strip bare
SETTINGS   := TRANSPORT BLE_AUTH WIFI_AUTH BOARD
TRANSPORT ?= $(firstword $(TRANSPORTS))
BLE_AUTH  ?= $(firstword $(BLE_AUTHS))
WIFI_AUTH ?= $(firstword $(WIFI_AUTHS))
BOARD     ?= $(firstword $(BOARDS))

check = $(if $(filter-out 1,$(words $(2)))$(filter-out $(3),$(2)),$(error $(1)=$(2): expected one of $(3)))
$(call check,TRANSPORT,$(TRANSPORT),$(TRANSPORTS))
$(call check,BLE_AUTH,$(BLE_AUTH),$(BLE_AUTHS))
$(call check,WIFI_AUTH,$(WIFI_AUTH),$(WIFI_AUTHS))
$(call check,BOARD,$(BOARD),$(BOARDS))
ifeq ($(TRANSPORT)-$(BLE_AUTH),$(filter-out wifi-bonded,wifi-$(BLE_AUTH)))
$(error BLE_AUTH=$(BLE_AUTH) needs BLE: TRANSPORT=ble or ble-wifi)
endif
ifeq ($(TRANSPORT)-$(WIFI_AUTH),$(filter-out ble-open,ble-$(WIFI_AUTH)))
$(error WIFI_AUTH=$(WIFI_AUTH) needs Wi-Fi: TRANSPORT=wifi or ble-wifi)
endif

VARIANT := $(strip $(filter-out transport-ble-wifi,transport-$(TRANSPORT)) \
  $(filter-out ble-auth-bonded,ble-auth-$(BLE_AUTH)) \
  $(filter-out wifi-auth-open,wifi-auth-$(WIFI_AUTH)) \
  $(filter-out board-strip,board-$(BOARD)))
# The default variant builds in .build/<profile>; any other gets its own dir — idf caches sdkconfig per dir.
BUILD_DIR := .build/$(PROFILE)$(if $(VARIANT),-$(subst $(eval) ,-,$(VARIANT)))
IMAGE := $(BUILD_DIR)/art-ac-strip.bin
FACTORY_IMAGE := $(BUILD_DIR)/art-ac-strip-factory.bin
SDKCFG := $(subst $(eval) ,;,$(strip sdkconfig.defaults sdkconfig.defaults.$(PROFILE) $(addprefix sdkconfig.,$(VARIANT))))

GCOVR := $(ROOT)/.toolchain/venv/bin/gcovr
# Apple Clang's coverage data needs `llvm-cov gcov`; on Linux, gcc's `gcov` works.
GCOV_EXEC ?= $(shell command -v llvm-cov >/dev/null 2>&1 && echo "llvm-cov gcov" || echo "gcov")

# Coverage thresholds (percentages). Lower if there's a justified reason.
COV_LINE_MIN   := 95
COV_BRANCH_MIN := 85

# Modules excluded from "every module has a test" check (one per line).
TEST_EXEMPT := app.c

define idf
	@export IDF_SKIP_CHECK_SUBMODULES=1 IDF_TOOLS_PATH=$(IDF_TOOLS_PATH) PATH="$(TOOLCHAIN)/bin:$$PATH"; . $(IDF_PATH)/export.sh >/dev/null && $(1)
endef

bootstrap: ## install pinned ESP-IDF + tools into .toolchain/
	@scripts/bootstrap.sh

debug:   ## profile modifier (default)
	@:
release: ## profile modifier
	@:

build: $(BUILD_DIR)/sdkconfig ## build firmware (`release build` for release)
	@echo ">>> build $(PROFILE) → $(BUILD_DIR)"
	$(call idf,idf.py -B $(BUILD_DIR) -D SDKCONFIG=$(BUILD_DIR)/sdkconfig -D SDKCONFIG_DEFAULTS="$(SDKCFG)" build)

flash: $(BUILD_DIR)/sdkconfig ## flash to XIAO over USB-Serial-JTAG (builds if stale)
	@echo ">>> flash $(PROFILE) → $(BUILD_DIR)"
	$(call idf,idf.py -B $(BUILD_DIR) -D SDKCONFIG=$(BUILD_DIR)/sdkconfig -D SDKCONFIG_DEFAULTS="$(SDKCFG)" flash)

boot: ## leave download mode after a USB flash: a watchdog reset into the app
	$(call idf,python -m esptool --chip esp32c3 --after watchdog-reset read-mac >/dev/null)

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

ota: $(BUILD_DIR)/sdkconfig ## flash over the air (BLE: ADDRESS=; Wi-Fi: HOST=; KEY=; CHANGE=1 to switch the strip's setup)
	@echo ">>> ota $(PROFILE) → build + push over $(if $(HOST),Wi-Fi to $(HOST),BLE)"
	$(call idf,idf.py -B $(BUILD_DIR) -D SDKCONFIG=$(BUILD_DIR)/sdkconfig -D SDKCONFIG_DEFAULTS="$(SDKCFG)" build)
	@uv run --script tools/ota.py $(if $(ADDRESS),-a $(ADDRESS),) $(if $(HOST),-H $(HOST),) $(if $(KEY),--key $(KEY),) \
	  --transport $(TRANSPORT) --ble-auth $(BLE_AUTH) --wifi-auth $(WIFI_AUTH) $(if $(CHANGE),--change,) $(IMAGE)

image: ## print the build's firmware image path (for scripts)
	@echo $(abspath $(IMAGE))

factory: $(BUILD_DIR)/sdkconfig ## build one image to flash at 0x0: bootloader, partition table, app
	$(call idf,idf.py -B $(BUILD_DIR) -D SDKCONFIG=$(BUILD_DIR)/sdkconfig -D SDKCONFIG_DEFAULTS="$(SDKCFG)" build merge-bin -o $(abspath $(FACTORY_IMAGE)))

# Each valid TRANSPORT/BLE_AUTH/WIFI_AUTH combination: its name, then its settings. An auth axis for a
# radio the build lacks has only its default.
variant-name = $(1)$(if $(filter wifi,$(1)),,.ble-auth-$(2))$(if $(filter ble,$(1)),,.wifi-auth-$(3))
variants: ## list every valid variant: name, then settings (one per line)
	@$(foreach t,$(TRANSPORTS),$(foreach b,$(if $(filter wifi,$(t)),$(firstword $(BLE_AUTHS)),$(BLE_AUTHS)),$(foreach w,$(if $(filter ble,$(t)),$(firstword $(WIFI_AUTHS)),$(WIFI_AUTHS)),echo "$(call variant-name,$(t),$(b),$(w)) TRANSPORT=$(t) BLE_AUTH=$(b) WIFI_AUTH=$(w)";)))

# idf.py reads the defaults only into a fresh sdkconfig: drop the generated one when a default changes.
$(BUILD_DIR)/sdkconfig: $(subst ;, ,$(SDKCFG)) $(BUILD_DIR)/.idf
	@rm -f $@

# A build dir configured by another ESP-IDF (its Python env, its components) can't be reused: start over.
$(BUILD_DIR)/.idf: $(IDF_PATH)/tools/cmake/version.cmake
	@rm -rf $(BUILD_DIR) && mkdir -p $(BUILD_DIR) && touch $@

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

help: ## list targets and build settings
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@echo; echo "Build settings (default first; see README.md#build-variants):"
	@$(foreach s,$(SETTINGS),printf "  %-16s %s\n" "$(s)=" "$($(s)S)";)
