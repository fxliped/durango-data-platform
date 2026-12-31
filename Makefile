.PHONY: check web worker

check:
	uv run pre-commit run --all-files
	uv run mypy src
	uv run alembic check
	uv run pytest

web:
	cd web && npm run lint && npm run build

# Background jobs (needs Redis: docker compose up -d). Pool: prefork (the default) runs
# each job in its own child process: DuckDB's memory and any crash stay isolated, and
# it's the only pool that enforces the soft/hard time limits (threads and solo don't).
# On macOS the children are spawned (fresh interpreters, no fork-safety issues with
# DuckDB/boto3); on Linux they fork, and app.py gives each child its own DB pool.
# --queues: "celery" (tables) and "images" (AI extraction). In production, run a
# separate worker per queue so each scales on its own.
worker:
	uv run celery -A durango.worker.app worker --pool=prefork --concurrency=2 --queues=celery,images --loglevel=INFO
