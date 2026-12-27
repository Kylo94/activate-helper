.PHONY: install lint type test run qr version-check version-sync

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

version-check:
	uv run python packaging/sync_version.py --check

version-sync:
	uv run python packaging/sync_version.py --fix
