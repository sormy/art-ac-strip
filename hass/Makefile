.DEFAULT_GOAL := all
UV ?= uv

# Remote Home Assistant host for `make deploy`.
#   HOST    ssh target (user@host or an ~/.ssh/config alias)
#   CONFIG  HA config dir on that host (the one with configuration.yaml)
HOST ?= root@homeassistant
CONFIG ?= /config
COMPONENT := custom_components/art_ac_strip
MAC ?=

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

test: ## Run unit tests
	$(UV) run pytest -q

coverage: ## Tests + coverage gate (≥95%, whole integration)
	$(UV) run coverage run -m pytest -q
	$(UV) run coverage report

bond: ## Bond the strip to the HA host adapter (open pairing window first; MAC= optional)
	ssh $(HOST) "bash -s -- $(MAC)" < scripts/bond.sh

unbond: ## Remove the strip's bond/trust/cache from the HA host adapter — also clears stale GATT (MAC= optional)
	ssh $(HOST) "bash -s -- $(MAC)" < scripts/unbond.sh

deploy: ## Copy the integration to a remote HA host (HOST=, CONFIG=) and restart
	ssh $(HOST) "rm -rf $(CONFIG)/$(COMPONENT) && mkdir -p $(CONFIG)/$(COMPONENT)"
	tar -C $(COMPONENT) --exclude='__pycache__' --exclude='*.pyc' -cf - . \
		| ssh $(HOST) "tar -C $(CONFIG)/$(COMPONENT) -xf -"
	ssh $(HOST) "ha core restart" || echo "Restart HA manually (no 'ha' CLI on host)"

clean: ## Drop caches
	rm -rf .pytest_cache .coverage htmlcov

.PHONY: help all sync lint format test coverage clean deploy bond unbond
