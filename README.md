# Durango 🦂 – The platform for making the best of your data

<p align="center">
  <img src="docs/assets/banner-dark.png" alt="Durango — turn data into decisions">
</p>


<p align="center">
  <img src="https://img.shields.io/badge/python-3.14-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.14">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Postgres-18-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="Postgres 18">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-FFC93C?style=flat-square" alt="License: MIT"></a>
  <!-- Add a CI status badge here once GitHub Actions is set up -->
</p>

<!-- One or two sentences: what it is + who it's for. Draft below, rewrite in your own words. -->
Durango is the open-source data platform for teams to upload their data and get clear insights they can act on, without being a data expert. The platform is built on the fundamentals of ease of use for everybody. Teams can utilize their data's full capabilities, and have access to features to turn data into impact, simply and without headache. Built first for humanitarian and crisis-response teams.

> **Status:** early development. APIs and data models will change.



## Key Capabilities / Features

<!-- Be honest about what works today vs. what's planned. Reviewers and contributors trust a README that doesn't oversell. -->

| Capability | Status |
|---|---|
| User accounts (create / fetch) | 🚧 In progress |
| Upload CSV / TSV data | 📋 Planned |
| Track changes across uploads | 📋 Planned |
| Insights on uploaded data | 📋 Planned |
| Shared organization workspaces | 📋 Planned |
| AI-assisted insights | 📋 Planned |

## Architecture

<!-- A diagram (even a simple Mermaid one) + the stack. Link to docs/design.md for the deep dive. -->

| Layer | Technology |
|---|---|
| API | Python 3.14, FastAPI |
| Database | PostgreSQL 18 (SQLAlchemy 2, Alembic migrations) |
| File storage | S3 (MinIO locally) — planned |
| Cache | Redis — planned |
| Local environment | Docker Compose, uv |

See [docs/design.md](docs/design.md) for the full design.

## Getting Started

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- [uv](https://docs.astral.sh/uv/)
- Python 3.14 (uv installs it for you)

### Setup

```bash
git clone https://github.com/fxliped/durango-data-platform.git
cd durango-data-platform
cp .env.example .env          # then set your own values
docker compose up -d          # start Postgres
uv sync                       # install dependencies
uv run uvicorn durango.main:app --reload
```

<!-- Add the migration step here once Alembic is set up: uv run alembic upgrade head -->


## Development

### Project structure

<!-- A short tree of the main folders and what lives in each. -->

```
src/durango/
├── main.py        # FastAPI app and routes
├── config.py      # settings, read from .env
└── db/            # database engine, models, schemas
docs/              # design doc and ADRs
tests/             # pytest tests
```

### Running checks

<!-- The commands a contributor runs before opening a PR. -->

```bash
uv run ruff check src tests
uv run mypy src
uv run pytest
```

Pre-commit runs formatting and lint checks on every commit (`uv run pre-commit install` once).

## Roadmap

<!-- The next 3-5 milestones, in order. Link GitHub issues or milestones once you use them. -->

## Design Decisions

<!-- Short list linking each Architecture Decision Record. One line on the "why" for each. -->

- [ADR 0001: Use PostgreSQL](docs/adr/0001-use-postgres.md) — ease of use, ACID compliance, and room to scale.

## Development

<!-- How to propose changes: branch → PR → review. Link a CONTRIBUTING.md once you write one. -->

## Security

<!-- How to report a vulnerability privately (e.g. GitHub Security Advisories), and a reminder that secrets never go in the repo. -->

## License

[MIT](LICENSE) © 2026 Felipe Duenas
