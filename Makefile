.PHONY: check web

check:
	uv run pre-commit run --all-files
	uv run mypy src
	uv run alembic check
	uv run pytest

web:
	cd web && npm run lint && npm run build
