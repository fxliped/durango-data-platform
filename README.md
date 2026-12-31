# Durango 🦂 – The platform for making the best of your data

<p align="center">
  <img src="docs/assets/banner-dark.png" alt="Durango — turn data into decisions">
</p>

<p align="center">
  <a href="https://github.com/fxliped/durango-data-platform/actions/workflows/ci.yml"><img src="https://github.com/fxliped/durango-data-platform/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.14-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.14">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Postgres-18-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="Postgres 18">
  <img src="https://img.shields.io/badge/DuckDB-Parquet-FFF000?style=flat-square&logo=duckdb&logoColor=black" alt="DuckDB + Parquet">
  <img src="https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black" alt="React 19">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-FFC93C?style=flat-square" alt="License: MIT"></a>
</p>

Durango is the open-source data platform for teams to upload their data and get clear insights they can act on, without being a data expert. The platform is built on the fundamentals of ease of use for everybody. Teams can utilize their data's full capabilities, and have access to features to turn data into impact, simply and without headache. Built first for humanitarian and crisis-response teams.

> **Status:** early development. The upload pipeline, sign-in, and workspaces work end to end. APIs and data models will still change.

## Features

| Capability | Status |
|---|---|
| Sign in with Google, GitHub, or email (OIDC via Keycloak) | ✅ Done |
| Upload CSV / TSV / images straight to S3 (presigned POST, up to 250 MB) | ✅ Done |
| Automatic profiling: CSV → Parquet with DuckDB, row count, column types, null counts | ✅ Done |
| Data preview and download | ✅ Done |
| Workspaces with roles (owner / editor / viewer), per-user access on every route | ✅ Done |
| Web app: homepage, datasets, workspaces (dark UI) | ✅ Done |
| AI extraction from photos: description, tags, and tables, checked by a person (Claude, off by default) | 🚧 Scaffolded |
| Invite members and share workspaces | 🚧 Next |
| Query datasets (filter / group / aggregate over Parquet) | 📋 Planned |
| Track changes across versions of a dataset | 📋 Planned |
| AI-assisted insights in plain language (Claude) | 📋 Planned |
| Background processing in Celery workers (Redis), with retries | ✅ Done |
| Offline-friendly, resumable uploads for poor field connections | 📋 Planned |

## Architecture

```mermaid
flowchart LR
    U[Browser<br/>React + TypeScript] -- "1. sign in (OIDC + PKCE)" --> K[Keycloak<br/>Google · GitHub · email]
    U -- "2. API calls with access token" --> A[FastAPI]
    A -- "verify token (JWKS)" --> K
    A -- metadata --> P[(PostgreSQL<br/>users · workspaces · datasets · columns)]
    A -- "3. presigned POST" --> U
    U -- "4. upload file directly" --> S[(S3<br/>raw/ · processed/)]
    A -- "5. queue job" --> R[(Redis)]
    R --> W[Celery worker]
    W -- "6. CSV → Parquet (DuckDB)" --> S
    W -- "profile: rows · columns" --> P
```

**Postgres holds facts about the data; object storage holds the data.** Uploaded files never pass through the API server: the browser sends them straight to S3, and the API queues a job on Redis that a separate Celery worker picks up: it converts the file to Parquet and records the profile in Postgres. Jobs survive API restarts, transient S3/database errors are retried with backoff, and a job that finally fails marks the upload failed instead of leaving it stuck. Queries run with DuckDB over the Parquet files, so user tables never bloat the metadata database.

| Layer | Technology |
|---|---|
| Web app | React 19, TypeScript, Vite, TanStack Query, react-oidc-context |
| API | Python 3.14, FastAPI, Pydantic v2 |
| Auth | Keycloak (OIDC); the API only verifies JWTs, so any OIDC provider works |
| Metadata database | PostgreSQL 18, SQLAlchemy 2, Alembic migrations |
| File storage | S3 (RustFS locally) |
| Processing | DuckDB → Parquet, in Celery workers (Redis broker) |
| Local environment | Docker Compose, uv |
| Quality | pytest (~98% coverage, moto + real-S3 integration tests), ruff, mypy, oxlint, GitHub Actions |

See [docs/design.md](docs/design.md) for the full design.

## Getting Started

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- [uv](https://docs.astral.sh/uv/) (installs Python 3.14 for you)
- [Node.js](https://nodejs.org/) 24

### Setup

```bash
git clone https://github.com/fxliped/durango-data-platform.git
cd durango-data-platform
cp .env.example .env             # then set your own values
docker compose up -d             # Postgres, S3 (RustFS), Redis, Keycloak
uv sync                          # Python dependencies
uv run alembic upgrade head      # create the database tables
uv run uvicorn durango.main:app --reload    # API → http://localhost:8000/docs
```

In a second terminal, start the worker that processes uploads:

```bash
make worker                      # Celery worker, takes jobs from Redis
```

The worker consumes two queues: `celery` (tables → Parquet) and `images` (AI extraction, with its own time limits and a rate limit). In production, run one worker per queue so slow AI calls never hold up table jobs.

On start, the worker installs the DuckDB extensions it needs (`httpfs`, `excel`) into `~/.duckdb/extensions`, so jobs never download anything mid-run. Production images should pre-install them at build time (`uv run python -c "from durango.upload.processing import install_duckdb_extensions as i; i()"`) so workers run without internet access.

In a third terminal:

```bash
cd web
cp .env.example .env.local
npm install
npm run dev                      # web app → http://localhost:5173
```

Email sign-up works out of the box. For Google or GitHub sign-in, create OAuth apps and put their client IDs and secrets in `.env` (redirect URI: `http://localhost:8080/realms/durango/broker/<google|github>/endpoint`).

## AI extraction from images

Durango can read photos of paper forms, tally sheets and whiteboards with Claude: it writes a short description and tags (e.g. "flooded road"), and if the image holds a table, it transcribes it into a dataset.

- **Off by default.** Nothing is sent anywhere unless you set `AI_EXTRACTION_ENABLED=true`.
- **Images leave your infrastructure.** When it's on, each uploaded image is sent to Anthropic's API. Field data can identify people (names, IDs, locations of vulnerable families), so decide with your data-protection lead before turning it on, and tell the people whose data you collect. The default model, `claude-opus-5-6`, requires your Anthropic organization to keep 30-day data retention; if your organization uses zero data retention, set `AI_MODEL=claude-opus-5-5`.
- **Every table needs human review.** A table read from an image lands as *Needs review*: someone with edit rights compares it with the image, fixes cells (the ones the AI was unsure about are highlighted), and approves it. Until then it isn't used as data. Images without a table only get a description and go straight to *Ready*.

To enable it:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

then set `AI_EXTRACTION_ENABLED=true` in `.env` (see `.env.example` for `AI_MODEL` and `AI_EFFORT`) and restart the API and the worker (the extraction job runs on the worker's `images` queue).

## Development

### Project structure

```
src/durango/
├── main.py          # FastAPI app: wires the routers, /health
├── config.py        # settings, read from .env
├── api/             # routes: auth (token check), users, workspaces, uploads
├── db/              # engine, models, schemas
├── upload/          # S3 storage, DuckDB processing, previews
├── worker/          # Celery app, background jobs, retry rules
├── extraction/      # AI extraction from images (Claude) + review data
└── migrations/      # Alembic
web/                 # React app
infra/keycloak/      # Keycloak realm (imported on first start)
tests/               # api/ (fast, S3 faked with moto), integration/ (real S3)
docs/                # design doc and ADRs
```

### Running checks

```bash
make check    # pre-commit (ruff), mypy, alembic check, pytest
make web      # oxlint + type-check + build
```

Pre-commit runs formatting and lint checks on every commit (`uv run pre-commit install` once). CI runs the same checks on every push and pull request.

## Roadmap

1. **Sharing:** invite members to workspaces, manage roles
2. **Querying:** filter / group / aggregate endpoint over Parquet with DuckDB
3. **AI insights:** plain-language findings on a dataset with the Claude API
4. **Reliability:** resumable multipart uploads for poor connections; clean up uploads stuck in pending/processing
5. **Scale:** a PySpark job writing partitioned Parquet; dataset versioning
6. **Production:** deploy to AWS (RDS, S3, Keycloak in production mode, HTTPS)

## Design Decisions

- [ADR 0001: Use PostgreSQL](docs/adr/0001-use-postgres.md): ease of use, ACID compliance, and room to scale.
- Files go straight to S3 with presigned POSTs: the API never carries large uploads, and S3 enforces the size limit.
- Postgres for metadata, Parquet + DuckDB for the data: fast columnar queries without loading every table into Postgres.
- Keycloak over a hosted auth service: free, self-hostable where data must stay in-region, and supports organisation SSO. The API only depends on standard OIDC.

## Contributing

Create a feature branch, keep commits small, and use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `chore:`, `test:`). Run `make check` and `make web` before pushing.

## Security

Please report vulnerabilities privately through [GitHub Security Advisories](https://github.com/fxliped/durango-data-platform/security/advisories/new), not in public issues. Secrets live only in `.env`, which is never committed.

## License

[MIT](LICENSE) © 2026 Felipe Duenas
