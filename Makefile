.PHONY: all setup test pre-commit-install

VENV := .venv
PYTHON := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
STAMP := $(VENV)/.installed

all: setup pre-commit-install

setup: $(STAMP)

$(STAMP): pyproject.toml | $(PYTHON)
	$(PIP) install -e ".[dev]"
	touch $(STAMP)

$(PYTHON):
	python3 -m venv $(VENV)

test: setup
	./scripts/run-tests.sh

pre-commit-install: setup
	$(PYTHON) -m pre_commit install
