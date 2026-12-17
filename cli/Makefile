.DEFAULT_GOAL := all
UV ?= uv

# Firmware image pushed by `make ota`; override with `make ota FW=/path/to.bin`.
FW ?= ../firmware/.build/release/art-ac-strip.bin
# Which strip, and over which link: ADDRESS=<BLE address>, or HOST=<host> for Wi-Fi; neither: the last pick.
STRIP := $(if $(ADDRESS),-a $(ADDRESS)) $(if $(HOST),-H $(HOST))

help:
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "} {printf "  %-12s %s\n", $$1, $$2}'

all: sync lint coverage  ## Build, lint, type-check, and test (default)

sync: ## Install dependencies (incl. dev group) into .venv
	$(UV) sync --all-groups

lint: ## Lint + format check + type check (ruff, pyright)
	$(UV) run ruff check
	$(UV) run ruff format --check
	$(UV) run pyright

format: ## Auto-format and auto-fix (ruff)
	$(UV) run ruff format
	$(UV) run ruff check --fix

status: ## Show strip status (scan + connect)
	$(UV) run art-ac-strip $(STRIP) status

ui: ## Interactive arrow-key control (live)
	$(UV) run art-ac-strip $(STRIP) ui

scan: ## List strips + advertised status (no connect)
	$(UV) run art-ac-strip scan

version: ## Print the running firmware version
	$(UV) run art-ac-strip $(STRIP) version

logs: ## Stream the firmware log (debug builds; Ctrl-C to stop)
	$(UV) run art-ac-strip $(STRIP) logs

ota: ## Push firmware over BLE or Wi-Fi (FW=path, default firmware release build)
	$(UV) run art-ac-strip $(STRIP) ota $(FW)

test: ## Run unit tests
	$(UV) run pytest -q

coverage: ## Tests + coverage gate (≥95% on pure modules)
	$(UV) run coverage run -m pytest -q
	$(UV) run coverage report

clean: ## Drop caches
	rm -rf .pytest_cache .coverage htmlcov dist build *.egg-info

.PHONY: help all sync lint format status ui scan version ota test coverage clean
