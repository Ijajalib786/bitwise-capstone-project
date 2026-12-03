# Phase 0: Setup and Foundations

**Goal:** a skeleton that runs (database, API, UI), config loaded from `config/.env`, and the shared data contracts defined and tested.
**Not in scope:** DB schema and sample emails (Phase 1), parsing, LLM calls, SQL logic, graph nodes.

## Current machine state (checked 2026-11-28)
| Tool | Status |
|---|---|
| Python 3.13.14 (Microsoft Store), pip 26.1.2 | OK |
| Git 2.54.0 | OK; project folder is not a repo yet |
| Docker 29.6.1, Compose v5.3.0 | OK; engine running (Linux containers) |
| Node.js 26.13.1 LTS, npm 11.20.0 | OK (installed 2026-11-28 via winget) |
| Claude Code 2.1.327, VS Code 1.148.0 | OK |
| Port 5432 | No listener |

## Decisions

### D1. Layout (resolved: ARCHITECTURE.md layout applied, CLAUDE.md updated)
The two docs originally disagreed:

| Item | CLAUDE.md | ARCHITECTURE.md |
|---|---|---|
| Category YAML | `categories/` | `backend/app/categories/definitions/` |
| SQL templates | `templates/` | `backend/app/sql/templates/` |
| Golden answers | `data/emails/` | `data/expected/` |
| Config | `app/config/` folder | `app/config.py` |

**Recommendation:** follow ARCHITECTURE.md (YAML and templates ship inside the backend image; answers stay apart from inputs) and update CLAUDE.md to match, including its `models`, `categories` and `observability` folders.

### D2. Dependencies outside the listed stack (approved; Python packages installed in `.venv`, frontend ones come with 0.7)
| Package | Why | When |
|---|---|---|
| `anthropic` | Claude API client | Phase 3 |
| `langgraph-checkpoint-sqlite` | SQLite checkpointer | Phase 5 |
| `pydantic-settings` | Typed `.env` config | Phase 0 |
| `python-multipart` | FastAPI file uploads | Phase 6 |
| `PyYAML` | Category definitions | Phase 1 |
| `pytest`, `httpx` | Tests, API test client | Phase 0 |
| `ruff` (dev) | Lint and format | Phase 0 |

Frontend: only React, Vite, TypeScript and Tailwind v3 (with PostCSS and Autoprefixer). TypeScript follows ARCHITECTURE.md's `.tsx` files.

`pyodbc` (SQL Server) is left out because we use PostgreSQL.

## Tasks

### 0.1 Prerequisites (you)
- [x] Install Node.js LTS (18 or later).
- [x] Start Docker Desktop and check that `docker info` succeeds.
- [ ] Get an Anthropic API key and Langfuse Cloud keys (public, secret, host).
- [ ] Create a Teams Workflow webhook URL. It can wait until Phase 6.
- [ ] Put keys in `config/.env` yourself once 0.3 creates `config/.env.example`. Don't paste them into chat.

Keys block nothing in Phase 0: they are optional in config until the phase that uses them.

### 0.2 Repository
- [x] `git init` on `main`.
- [x] `.gitignore`: `.env`, `.venv/`, `node_modules/`, `__pycache__/`, `dist/`, `data/runs/`, `*.sqlite*`.
- [x] `.gitattributes` for consistent line endings (Windows host, Linux containers).
- [x] Folder skeleton per D1. Python packages get `__init__.py`; add no placeholder modules for later phases.
- Note for 0.7: `frontend/` now holds empty folders, so scaffold Vite without letting it delete existing files.
- [x] README stub: purpose and quickstart.

### 0.3 Configuration
`config/.env.example` (placeholders only):

| Variable | Default / note |
|---|---|
| `ANTHROPIC_API_KEY` | empty |
| `ANTHROPIC_MODEL` | `claude-opus-5-5`; change to trade quality for cost |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` (or `LANGFUSE_HOST`) | empty / cloud URL for the project's region |
| `TEAMS_WEBHOOK_URL` | empty (notifications off) |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | local-only dummy values; container admin |
| `SANDBOX_DB_HOST`, `SANDBOX_DB_PORT`, `SANDBOX_DB_NAME` | `localhost`, `5432`, `scriptsmith_sandbox` |
| `SANDBOX_DB_USER`, `SANDBOX_DB_PASSWORD` | restricted role, created in Phase 1 |
| `CONFIDENCE_THRESHOLD` | `0.80` |
| `APP_DB_PATH`, `RUNS_DIR` | `data/app.sqlite`, `data/runs` |

- [x] `backend/app/config.py`: `Settings` with secrets typed as `SecretStr`; resolves `config/.env` and data paths from the repo root, so the working directory doesn't matter.
- [x] Safety guard: reject any `SANDBOX_DB_HOST` other than `localhost`, `127.0.0.1` or `db` (the Compose service name). This enforces rule 2 from the start.

### 0.4 Sandbox database
- [x] `docker-compose.yml` with only the `db` service: a pinned PostgreSQL major version, named volume, `pg_isready` healthcheck, port bound to `127.0.0.1` only.
- [x] Compose database name matches `SANDBOX_DB_NAME`. Schema, seed and restricted role come in Phase 1.
- Backend and frontend containers come in Phase 8; until then they run on the host.

### 0.5 Backend skeleton
- [x] `.venv` in the repo root, `requirements.txt` beside it, created by `scripts/setup_venv.py`.
- [x] One `requirements.txt` with runtime and development sections (merged by choice; the container will include the dev tools). The Phase 8 backend image builds from the repo root so it can reach it.
- [x] Listed stack installed in `.venv` and pinned (`pip check` clean, all imports pass).
- [x] D2 Python extras installed and pinned.
- [x] `app/main.py`: app factory, CORS limited to the Vite dev origin, `GET /api/health`.
- [x] Health returns app status only, with no config values. DB connectivity is checked by Compose for now.

### 0.6 Data contracts (`backend/app/models/`)
- [x] `fields.py`: `FieldValue`, `Classification`; confidence restricted to 0..1.
- [x] `reports.py`: `CheckResult`, `StaticReport`, `SandboxReport`, `ReviewDecision`, `ExecutionReport`.
- [x] `state.py`: `RequestState`, `EmailContent`, `ImageRef`, `RunEvent`, `RunStatus`.
- `RunStatus`: `received, processing, awaiting_review, approved, rejected, clarification_sent, failed`.
- Images are stored as file paths, not bytes, so checkpoints stay small.
- `ReviewDecision`: `approve | edit | reject | clarify`. Reviewer name is required; reason is required for reject, a note for clarify, edits for edit.
- `RequestState.can_approve` is true only when a static report and a sandbox report both exist and both passed. A static report with no checks counts as failed. The API and graph reuse this one rule.

### 0.7 Frontend skeleton
- [x] Vite React + TypeScript template; Tailwind **v3** (`tailwindcss@3`, since the default install is a newer major).
- [x] Vite proxy for `/api` to `localhost:8000`.
- [x] One page showing backend health. No routing or other pages until Phase 7.

### 0.8 Tests and docs
- [x] `test_health.py`: endpoint responds.
- [x] `test_config.py`: loads without API keys; non-local DB host rejected; secrets masked in `repr`.
- [x] `test_models.py`: out-of-range confidence rejected; decision requirements enforced; `can_approve` false when a report is missing, empty or failed.
- [x] Update CLAUDE.md (layout, real commands) and README.
- [ ] First commit, after confirming `config/.env` is not staged.

## Order and dependencies
D1 and D2 → 0.2 → 0.3 → (0.5 → 0.6 → 0.8 tests), with 0.4 and 0.7 independent.
Without Node, 0.7 waits. Without the Docker engine, 0.4 can be written but not verified. Everything else can proceed.
Estimate: about half a day to one day.

## Exit criteria
| Check | Command | Expected |
|---|---|---|
| DB healthy | `docker compose --env-file config/.env up -d db` then `docker compose --env-file config/.env ps` | `healthy` |
| API up | `python -m uvicorn app.main:app --reload --app-dir backend`, open `/api/health` | 200 |
| UI up | `npm run dev` (in `frontend/`) | Page shows backend OK |
| Tests | `python -m pytest backend/tests` | All pass |
| Lint, build | `python -m ruff check backend`, `npm run build` (in `frontend/`) | Clean |
| Secrets safe | `git status --ignored` | `config/.env` ignored |

## Build notes (Phase 0 result)
Verified: DB healthy (PostgreSQL 18.7, loopback only); UI shows "Backend OK" through the API; 50 tests pass; ruff lint and format clean; UI builds; `.env` is ignored.

Later reorganization: environment files moved to `config/`, documents to `docs/`. Compose commands need `--env-file config/.env`.

Differences from the plan above:
- `POSTGRES_DB` was dropped. Compose uses `SANDBOX_DB_NAME`, so the two names cannot drift.
- `SANDBOX_DB_NAME` and `SANDBOX_DB_USER` must be plain identifiers, so a connection string cannot override the host check.
- `StaticReport` and `SandboxReport` carry `sql_sha256`; `can_approve` requires it to match the current SQL, so old results cannot approve a changed script. Phases 4 and 5 must set it.
- `passed` is computed on both reports. A sandbox run expecting 0 rows never passes.
- `FieldValue.value` does not accept floats. Amounts are strings.
- `ExecutionReport` refuses to build without an approve decision and passing checks.
- `.claude/launch.json` defines the `api` and `web` preview servers (the Node path is specific to Windows).

Still open: API keys and Teams webhook (needed from Phase 3 and 6), and the first commit.
