# Psyched Up Fantasy

Fantasy NCAA swimming proof of concept: friends form a league for one meet, snake-draft swimmers and relays, and score on NCAA finals places.
Backend is FastAPI + Postgres + Redis (async SQLAlchemy 2.0, Alembic, Pydantic v2).
Ingestion workers are standalone Python scripts that parse PDFs/live results and talk to the backend only over its HTTP ingestion API.
Frontend is React + Vite + TypeScript.

## Imports

@.cursor/rules/project-context.mdc
@.cursor/rules/backend.mdc
@.cursor/rules/frontend.mdc
@.cursor/rules/workers.mdc
@.cursor/skills/incremental-implementation/SKILL.md
@docs/agent-tasks.md

In `docs/agent-tasks.md`, the "Shared decisions" and "Rules for every task" sections apply to all work; the rest are per-task specs.

## Layout

- `backend/routers/` — thin FastAPI routers
- `backend/services/` — business logic
- `backend/schemas/` — Pydantic v2 request/response models
- `backend/db/models/` — SQLAlchemy models (migrations in `backend/alembic/versions/`)
- `backend/dependencies/` — FastAPI dependencies (e.g. current user)
- `backend/scripts/` — dev/admin scripts (`python -m backend.scripts.<name>`)
- `backend/tests/` — backend pytest suite
- `workers/parsers/` — PDF/text parsers
- `workers/tests/` — worker pytest suite
- `workers/fixtures/` — test fixtures (`fixtures/local/` is gitignored, holds real PDFs)
- `frontend/` — React app

## Run

From the repo root:

```bash
docker compose up -d                                   # Postgres (5433) + Redis (6379)
cd backend && .venv/bin/alembic upgrade head && cd ..
backend/.venv/bin/python -m backend.scripts.seed
backend/.venv/bin/uvicorn backend.main:app --reload
backend/.venv/bin/python -m pytest backend/tests -q
backend/.venv/bin/python -m pytest workers/tests -q
```

In a git worktree, use the main checkout's venv: `/Users/gseversen/code/psyched-up-fantasy/backend/.venv/bin/python`.

## Conventions

- Times are integer centiseconds, in fields named `*_cs`.
- Routers `commit()`; services only `flush()`.
- `workers/` never imports from `backend/` and never touches the DB.

## Git

Gunnar has authorized agents working a task to commit and push **their own task branch** (`task/*`, `lane/*`) without asking each time:
- Commit after each slice once that slice's tests pass. Message format: `Tn slice k: <imperative summary>`.
- Push right after each commit: `git push -u origin <branch>`.

Without Gunnar's explicit OK, never:
- commit to `main`
- push `main`
- merge anything into `main`
- force-push
- rebase commits that are already pushed
- delete a branch
