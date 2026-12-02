.PHONY: install lint type test run qr

install:
	uv sync

lint:
	uv run ruff check .

type:
	uv run mypy src

test:
	uv run pytest

run:
	uv run python -m app.cli

qr:
	uv sync --group qr
