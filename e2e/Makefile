# art-ac-strip hardware E2E — BLE tests against a real strip (debug build).
# Find the strip:  make list   →   set it once:  export STRIP_ADDR=AA:BB:CC:DD:EE:FF
# `uv run` auto-creates/syncs .venv, so `make smoke` just works.

# Quiet dots by default; `make <target> V=1` prints each test name as it runs. Either way a live
# per-test report is written to e2e/.pytest-last.log.
PYTEST := uv run pytest $(if $(V),-v,-q)
ADDR   := $(if $(STRIP_ADDR),--strip-addr $(STRIP_ADDR),)

.PHONY: help setup list bond unbond smoke main extended regression bonded hmac wifi test all integ integ-quick clean

help: ## list targets
	@grep -hE '^[a-z_-]+:.*## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN{FS=":.*## "}{printf "  \033[36m%-12s\033[0m %s\n",$$1,$$2}'

setup: ## pre-warm the venv (optional; uv run does it on demand)
	uv sync

list: ## scan for strips in range (address + RSSI) — pick one for STRIP_ADDR
	uv run python harness.py

bond: ## pair with the strip (open its window + auto-accept the OS dialog)
	uv run python bondctl.py bond

unbond: ## forget the host's bond to the strip
	uv run python bondctl.py unbond

smoke: ## 1-minute liveness — run first
	$(PYTEST) -m smoke $(ADDR)

main: ## core contract: control + notify + advertised state
	$(PYTEST) -m main $(ADDR)

extended: ## lifecycle: window, policy-at-boot, reboot persistence
	$(PYTEST) -m extended $(ADDR)

regression: ## the shipped-bug catalog
	$(PYTEST) -m regression $(ADDR)

bonded: ## bonded-only (pairs and factory-resets)
	$(PYTEST) -m bonded $(ADDR)

hmac: ## open+hmac-cmd only
	$(PYTEST) -m hmac $(ADDR)

wifi: ## Wi-Fi builds: the REST API over the LAN (needs E2E_WIFI_SSID + E2E_WIFI_PSK)
	$(PYTEST) -m wifi $(ADDR)

test: ## every applicable test (each run starts from a factory-reset, host-forgotten clean slate)
	$(PYTEST) $(ADDR)

all: ## alias for `test` — every applicable test
	$(PYTEST) $(ADDR)

integ: ## the whole matrix: build, flash, and test every firmware variant (bench.toml)
	uv run python matrix.py $(VARIANTS)

integ-quick: ## the matrix, smoke + Wi-Fi + CLI + Home Assistant only
	uv run python matrix.py --quick $(VARIANTS)

clean: ## drop the venv and caches (keeps uv.lock)
	rm -rf .venv .pytest_cache __pycache__
