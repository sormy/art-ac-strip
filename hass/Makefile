.DEFAULT_GOAL := help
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

sync: ## Install dependencies (incl. dev group) into .venv
	$(UV) sync --all-groups

test: ## Run unit tests
	$(UV) run pytest -q

coverage: ## Tests + coverage gate (≥95%, whole integration)
	$(UV) run coverage run -m pytest -q
	$(UV) run coverage report

bond: ## Bond the strip to the HA host adapter (open pairing window first; MAC= optional)
	ssh $(HOST) "bash -s -- $(MAC)" < scripts/bond.sh

deploy: ## Copy the integration to a remote HA host (HOST=, CONFIG=) and restart
	ssh $(HOST) "rm -rf $(CONFIG)/$(COMPONENT) && mkdir -p $(CONFIG)/$(COMPONENT)"
	scp -r $(COMPONENT)/. $(HOST):$(CONFIG)/$(COMPONENT)/
	ssh $(HOST) "ha core restart" || echo "Restart HA manually (no 'ha' CLI on host)"

clean: ## Drop caches
	rm -rf .pytest_cache .coverage htmlcov

.PHONY: help sync test coverage clean deploy
