.PHONY: install lint type test run qr version-check version-sync mcp-serve mcp-test hotfix-publish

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

mcp-serve:
	uv run --group mcp python mcp_server.py

mcp-test:
	uv run --group mcp pytest tests/test_mcp_server.py

hotfix-publish:
	uv run python packaging/publish_hotfix.py
