PYTHON ?= python3
PYTHONPATH := src

.PHONY: help venv install test lint format typecheck build clean smoke dist

help:
	@echo "make install     - install the package (editable) into the active interpreter"
	@echo "make test        - run the standard-library test suite"
	@echo "make lint        - run ruff (optional dependency)"
	@echo "make typecheck   - run mypy in strict mode (optional dependency)"
	@echo "make smoke       - start a throw-away instance, hit its endpoints, stop it"
	@echo "make dist        - build the release tarball"

install:
	$(PYTHON) -m pip install --editable .

test:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m unittest discover -s tests -t . -v

lint:
	$(PYTHON) -m ruff check src tests

format:
	$(PYTHON) -m ruff format src tests

typecheck:
	$(PYTHON) -m mypy

build:
	$(PYTHON) -m build

smoke:
	bash scripts/smoke-test.sh

dist:
	bash scripts/build-dist.sh

clean:
	rm -rf build dist *.egg-info .mypy_cache .ruff_cache .pytest_cache
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
