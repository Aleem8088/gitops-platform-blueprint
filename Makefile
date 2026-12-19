# Everything CI runs is a make target, so a red check can be reproduced
# locally with the same command. Tools come from scripts/install-tools.sh
# (linux/amd64); on other machines use `make docker-ci`.

SHELL := bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

ROOT      := $(abspath .)
TOOLS_BIN ?= $(ROOT)/.tools/bin
VENV      ?= $(ROOT)/.venv
PYTHON    ?= $(VENV)/bin/python
export PATH := $(TOOLS_BIN):$(VENV)/bin:$(PATH)

SHELL_SCRIPTS := $(wildcard scripts/*.sh e2e/*.sh)

.PHONY: help
help: ## list targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

.PHONY: tools
tools: ## install pinned CLI tools into .tools/bin
	TOOLS_BIN=$(TOOLS_BIN) bash scripts/install-tools.sh

$(VENV)/.installed: requirements-dev.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --quiet --disable-pip-version-check -r requirements-dev.txt
	touch $@

.PHONY: venv
venv: $(VENV)/.installed ## create .venv with pinned Python dev dependencies

.PHONY: lint
lint: venv ## yamllint, ruff, shellcheck, helm lint
	yamllint --strict .
	ruff check scripts tests
	ruff format --check scripts tests
	shellcheck $(SHELL_SCRIPTS)
	for team in teams/*.yaml; do helm lint --strict charts/team-namespaces -f "$$team"; done

.PHONY: render
render: ## kustomize build / helm template everything into build/rendered
	bash scripts/render.sh

.PHONY: validate
validate: render venv ## kubeconform with CRD schemas + kyverno apply on app overlays
	PYTHON=$(PYTHON) bash scripts/validate.sh

.PHONY: policy-test
policy-test: ## kyverno test for every policy
	kyverno test platform/kyverno-policies/tests --remove-color

.PHONY: unit-test
unit-test: venv render ## pytest (promote script, schema generator, Lua health checks, team chart, repo rules)
	$(PYTHON) -m pytest

.PHONY: test
test: unit-test policy-test ## all offline tests

.PHONY: ci
ci: lint test validate ## everything the CI workflow runs except e2e

.PHONY: e2e
e2e: ## kind cluster + Argo CD bootstrapped from the public repo (needs Docker)
	bash e2e/run.sh

.PHONY: promote
promote: venv ## promote an image: make promote APP=storefront/podinfo FROM=dev TO=staging
	$(PYTHON) scripts/promote.py --app "$(APP)" --from "$(FROM)" --to "$(TO)"

.PHONY: docker-ci
docker-ci: ## run `make tools ci` inside a python:3.12 container (any OS with Docker)
	docker run --rm -v "$(ROOT):/work" -w /work -e TOOLS_BIN=/opt/tools \
	  -e VENV=/opt/venv python:3.12 bash -c 'apt-get update -qq && apt-get install -y -qq make xz-utils >/dev/null && make tools ci'

.PHONY: clean
clean: ## remove build output
	rm -rf build
