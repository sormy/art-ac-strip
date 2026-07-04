# art-ac-strip hardware E2E — BLE tests against a real strip (debug build).
# Set the strip's address once:  export STRIP_ADDR=40:4C:CA:F4:E5:A2
# `uv run` auto-creates/syncs .venv, so `make smoke` just works.

PYTEST := uv run pytest
ADDR   := $(if $(STRIP_ADDR),--strip-addr $(STRIP_ADDR),)

.PHONY: help setup smoke main extended regression bonded hmac test destructive all clean

help: ## list targets
	@grep -hE '^[a-z_-]+:.*## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN{FS=":.*## "}{printf "  \033[36m%-12s\033[0m %s\n",$$1,$$2}'

setup: ## pre-warm the venv (optional; uv run does it on demand)
	uv sync

smoke: ## 1-minute liveness — run first
	$(PYTEST) -m smoke $(ADDR)

main: ## core contract (control, state, policy)
	$(PYTEST) -m main $(ADDR)

extended: ## lifecycle: window, policy-at-boot, reboot persistence
	$(PYTEST) -m extended $(ADDR)

regression: ## the shipped-bug catalog
	$(PYTEST) -m regression $(ADDR)

bonded: ## bonded-only (destructive; pairs and factory-resets)
	$(PYTEST) -m bonded --destructive $(ADDR)

hmac: ## open+hmac-only
	$(PYTEST) -m hmac $(ADDR)

test: ## the non-destructive suite (control, state, policy, reboots)
	$(PYTEST) $(ADDR)

destructive: ## ONLY the destructive tests (factory-reset, bond mutation)
	$(PYTEST) -m destructive --destructive $(ADDR)

all: ## every test applicable to the flashed firmware (non-destructive + destructive)
	$(PYTEST) --destructive $(ADDR)

clean: ## drop the venv and caches (keeps uv.lock)
	rm -rf .venv .pytest_cache __pycache__
