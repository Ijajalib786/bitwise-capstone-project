# Phase 6 Plan: REST API, live events, audit store, Langfuse and Teams

## Context
Phases 3-5 produced a working graph (`RunService`: start, pause at review, resume, package) that only scripts can drive. Phase 6 makes it a product backend: HTTP endpoints, a live event stream, a persistent audit record, traces in Langfuse and Teams messages. Exit criterion: the full flow works over HTTP; traces appear in Langfuse; Teams messages are built and delivered (to a fake in tests).

Your decisions: reviewer is a **typed name, no login, API local only (127.0.0.1)**; Langfuse traces **include content** (email text, extracted values, Claude's answers; never images or SQL); Teams is **built and tested against a fake**, the real send stays off until `TEAMS_WEBHOOK_URL` is set.

**Not in scope:** the UI (Phase 7), other categories, auth/login. No new packages (`fastapi`, `sse-starlette`, `python-multipart`, `langfuse 5.2.0`, `httpx2` are installed). No Claude calls in tests, so **no credits are spent**; nothing is sent to Langfuse or Teams unless you run the opt-in check command.

## Rules this phase must keep
Approval only through the graph; the API repeats the guard (`can_approve` for exactly the current SQL) and answers 409 instead of resuming. Everything from the client and the email is untrusted. The server stamps decision time (a client-supplied timestamp is ignored). Events and notifications never contain SQL or secrets. Failures in Langfuse or Teams never stop or fail a run.

## Design

### Audit store (`backend/app/audit/store.py`, SQLite `data/app.sqlite`, WAL mode)
Tables created idempotently: `requests` (run_id, status, category, source_name, created/updated, row_count, flag_count, error, package_path, reviewer, decision, decided_at), `events` (seq autoincrement, run_id, ts, node, level, message), `decisions` (every decision, including refused ones: reviewer, kind, reason, note, edits JSON, outcome, ts), `settings` (runtime threshold, teams on/off). One short-lived connection per call, so any thread can write. The listener hook already in `GraphDeps` writes events; the service updates `requests` after every graph step.

### Run service (`backend/app/graph/runner.py`, new `backend/app/api/service.py`)
- Split `RunService.start_*` into `create_*` (writes sources, returns run id at once) and `execute` (runs the graph), so `POST` can answer **202 immediately** and a worker thread (small `ThreadPoolExecutor`) runs the graph. Tests inject a same-thread executor.
- Per-run lock: a second decision while one is being processed gets **409**.
- Startup recovery: runs left `processing` by a crash are marked `failed` ("interrupted by a restart").
- The Claude client is built when a run starts. With no `ANTHROPIC_API_KEY` the API still starts and answers submissions with a clear **503**.

### Endpoints (`backend/app/api/`, all under `/api`)
| Method | Path | Notes |
|---|---|---|
| POST | `/requests` | multipart: `file` (.eml/.msg) **or** `text` + `images[]`, optional `category`. Size and count caps are enforced while reading; file name is display-only. Returns 202 `{run_id}` |
| GET | `/requests` | history: status filter, paging |
| GET | `/requests/{id}` | state, flags, extraction, SQL, both reports, review payload, `can_approve` and why not |
| GET | `/requests/{id}/events` | **SSE**: replays stored events (supports `Last-Event-ID`), then follows new ones from the database; pings; closes on a terminal status |
| GET | `/requests/{id}/images/{n}` | the verified PNG (n must be an existing image number; no path from the client) |
| POST | `/requests/{id}/review` | `ReviewDecision` body. Checks first (same function the graph uses): run waiting? approve allowed? edit targets valid and under the limit? Failure gives 409/422 and is recorded; success resumes in a worker and returns the new state |
| GET | `/requests/{id}/package` (+ `/sql`, `/report`) | zip or single file; **only** for an approved run whose files exist |
| GET | `/templates` | categories: fields and roles, target table, row-count rule, whether a template exists |
| GET / PUT | `/config` | confidence threshold (0-1, applies to new runs), Teams on/off; GET shows folders read-only. The webhook URL is **never returned** and is not settable by the API (env only), so the API cannot be used to redirect messages. |

Run IDs are validated everywhere (`[A-Za-z0-9_-]{1,64}`), responses use explicit models, and errors are short fixed messages.

### Langfuse (`backend/app/observability/langfuse_utils.py`)
- A `Tracer` that is a **no-op without keys**. One trace per run with a deterministic id (`create_trace_id(seed=run_id)`), so a resume after a restart joins the same trace.
- A span per node (wrapper in `graph/builder.py`: status, error, flag counts). A `TracingClient` wraps the `LLMClient` and records one **generation per Claude call** (including repairs): model, tokens, cache tokens, latency and, as chosen, the text of the request and Claude's answer. Images are replaced by "image N" and SQL is never sent.
- Scores on the trace: lowest field confidence, flag count, `static_checks_passed`, `sandbox_passed` (boolean), and the reviewer's decision (categorical, with the reason as comment) plus edit count.
- `flush()` at shutdown; every call wrapped so an outage cannot affect a run.

### Teams (`backend/app/notify/teams.py`)
Messages (review pending, approved, rejected, clarification drafted) as an Adaptive Card payload: run id, category, rows, flag count, status and a link `APP_BASE_URL/requests/{id}`. No email text, no SQL. Sent from the service on **status transitions** (so an edit loop does not repeat "pending"), in a worker thread, with retry and exponential backoff, via `httpx2`. The URL must be `https` and on an allow-list of Microsoft webhook hosts; it is never logged. Off when empty.

### Settings additions (`config.py`, `config/.env.example`)
`APP_BASE_URL` (default `http://localhost:5173`), `LANGFUSE_CAPTURE_CONTENT` (default true per your choice), `MAX_UPLOAD_MB`, `MAX_UPLOAD_IMAGES`; Teams URL validator. `.env.example` stays current.

### Developer check (`scripts/check_integrations.py`)
Opt-in, run by you: `--langfuse` sends one test trace, `--teams` sends one sample message (needs the URL). Nothing is sent without the flag.

## Files
New: `backend/app/audit/store.py`, `backend/app/api/{service,schemas,deps,requests,events,templates,config_routes}.py`, `backend/app/notify/teams.py`, `backend/app/observability/langfuse_utils.py`, `scripts/check_integrations.py`, tests in `backend/tests/api/`.
Changed: `backend/app/main.py` (lifespan: store, service, tracer, recovery, shutdown flush), `backend/app/graph/{runner,builder,deps}.py` (create/execute split, tracer hook, shared decision check), `backend/app/config.py`, `config/.env.example`, docs (`ARCHITECTURE.md` API section and diagram, `CLAUDE.md`, `README.md`, `docs/PHASE6_PLAN.md`).
Reused: `RunService`, `GraphDeps.listener`, `ReviewDecision`, `RequestState.can_approve`, `human_review._refusal`, `write_package`, `load_categories`, `AnthropicClient.from_settings`, the graph test helpers (`FakeLLM`, `offline_prepare`).

## Tests (no network, no credits)
- **API (`backend/tests/api/`, FastAPI TestClient, FakeLLM, stand-in sandbox):** submit file and pasted text (202, then state), category override, oversize and wrong-type uploads, history and filters, state view, image endpoint (bad numbers, traversal strings), approve to package download, reject, clarify, edit loop, **approve refused with 409 when checks failed**, wrong status, double decision, invalid decisions, client timestamp ignored, package 404/409 before approval, templates, config (threshold range, webhook never returned).
- **SSE:** stored events replay in order, `Last-Event-ID` resumes, stream ends on terminal status, unknown run is 404.
- **Audit:** events, requests and decisions rows (including refused decisions); recovery marks stuck runs failed; the store works from several threads.
- **Teams (fake transport):** payload content has no email text or SQL; one message per transition; retry on failure; failure never fails the run; bad webhook hosts refused.
- **Langfuse (fake client):** no-op without keys; trace id is stable per run; spans and generations created; scores written; content mode on/off; images never included; exceptions swallowed.
- **Database (`-m db`):** one full flow over HTTP against the real sandbox.

## Order
1 settings and audit store; 2 runner split, service, executor, recovery; 3 endpoints and schemas; 4 SSE; 5 Teams; 6 Langfuse tracer and client wrapper; 7 tests throughout, then `-m db`; 8 `check_integrations.py` and docs; 9 final verification. About three days.

## Verification
```powershell
.\.venv\Scripts\python.exe -m pytest                  # offline, incl. API tests
.\.venv\Scripts\python.exe -m pytest -m db            # full flow over HTTP on the real sandbox
.\.venv\Scripts\python.exe -m ruff check backend data/tools scripts
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1   # start the API; open /docs
.\.venv\Scripts\python.exe scripts\check_integrations.py --langfuse   # you run: sends one test trace
```
Manual end-to-end with real Claude (spends a few cents, only on your go-ahead): upload `E02` through `/docs`, watch `/events`, approve, download the package, then look for the trace in Langfuse.

**Done when:** every endpoint works over HTTP with the checks above; approval is impossible over HTTP when the checks failed; events replay and stream; Teams and Langfuse code is verified against fakes; lint and all tests pass. Committing stays yours.

## Risks
| Risk | Handling |
|---|---|
| SQLite contention between the checkpointer, audit writes and several threads | WAL mode, busy timeout, short connections, per-run lock; a threads test |
| Background work lost on restart | Paused runs are checkpointed; `processing` runs are marked failed at startup |
| Approval bypass over HTTP | Same decision check as the graph, 409 before resuming, graph and `finalize` check again; tests for each refusal |
| Upload abuse (size, paths, content types) | Caps while reading, parser identifies formats from bytes, names display-only, run id regex |
| Secrets or data leaking via config/notifications | Webhook env-only and never returned; messages carry no email text or SQL; Langfuse never gets images or SQL |
| Content sent to Langfuse | Chosen by you; one setting turns it off |
| Langfuse or Teams outage | Every call wrapped; run never fails because of them |

## Build notes (what changed from the plan)
- Package endpoints answer **404** (not 409) until the run is approved.
- `RunService.start_*` is now `create_*` + `execute`; shared test helpers moved to `backend/tests/support.py` (pytest path extended in `pyproject.toml`).
- `human_review._refusal` became the public `refusal`, reused by the API.
- Events are replayed from SQLite by polling (0.5 s) rather than an in-memory queue, so a restart or a second client sees the same stream.
- Tests: API, SSE, audit store, Teams (fake transport), Langfuse (fake client) and one `-m db` flow over HTTP. No Claude, Langfuse or Teams call is made by any test.
