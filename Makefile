.PHONY: install test lint format run demo validate inspect init-db docker-build docker-run clean
PY ?= python

install:
	$(PY) -m pip install -e ".[dev]"

lint:
	ruff check .
	ruff format --check .

format:
	ruff check --fix .
	ruff format .

test:
	pytest

run:
	$(PY) -m civicpulse.cli run

validate:
	$(PY) -m civicpulse.cli validate

inspect:
	$(PY) -m civicpulse.cli inspect

init-db:
	$(PY) -m civicpulse.cli init-db

# Runs the full pipeline on the bundled SYNTHETIC demo files (no client data needed).
demo:
	$(PY) -m civicpulse.cli run --input tests/fixtures/demo

docker-build:
	docker compose build

docker-run:
	docker compose run --rm civicpulse run

clean:
	rm -rf .pytest_cache .ruff_cache build dist *.egg-info
