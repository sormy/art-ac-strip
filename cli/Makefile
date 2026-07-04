.DEFAULT_GOAL := help
UV ?= uv

# Firmware image pushed by `make ota`; override with `make ota FW=/path/to.bin`.
FW ?= ../firmware/.build/release/art-ac-strip.bin

help:
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "} {printf "  %-12s %s\n", $$1, $$2}'

sync: ## Install dependencies (incl. dev group) into .venv
	$(UV) sync --all-groups

status: ## Show strip status (scan + connect)
	$(UV) run art-ac-strip status

ui: ## Interactive arrow-key control (live)
	$(UV) run art-ac-strip ui

scan: ## List strips + advertised status (no connect)
	$(UV) run art-ac-strip scan

version: ## Print the running firmware version
	$(UV) run art-ac-strip version

ota: ## Push firmware over BLE (FW=path, default firmware release build)
	$(UV) run art-ac-strip ota $(FW)

test: ## Run unit tests
	$(UV) run pytest -q

coverage: ## Tests + coverage gate (≥95% on pure modules)
	$(UV) run coverage run -m pytest -q
	$(UV) run coverage report

clean: ## Drop caches
	rm -rf .pytest_cache .coverage htmlcov dist build *.egg-info

.PHONY: help sync status ui scan version ota test coverage clean
