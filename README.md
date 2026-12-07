# ScriptSmith

A human-supervised AI agent that turns payment-operations data-correction emails (text and screenshots) into validated SQL scripts. A named reviewer must approve every script, and the agent never runs a change against a real database. All data in this project is synthetic.

**Status:** Phase 7 done: the reviewer UI (see "Use the UI"). Phase 6 done: REST API, live event stream (SSE), audit store, Langfuse tracing and Teams messages (see "API"). Phase 5 done: the LangGraph workflow runs email, review pause and package (see "Run the whole graph"). Phase 4 done on the chargeback slice: SQL is built from a template, checked by a strict rule engine and tried on the sandbox with a guaranteed rollback (see "See the SQL for a sample"). Phase 3 summary: The foundation, the seeded sandbox database, the Chargeback Status Update category, five sample emails, the email parser and the Claude layer (classify, extract, clarify, validation, scoring) exist. The live evaluation on `claude-sonnet-5-5` passed all 15 runs (5 emails x 3 repeats). The other four categories and remaining samples are still to come. The LangGraph workflow, API and UI (Phases 5-7) are still to come. Nothing here calls Claude unless you run the live evaluation.

## Prerequisites
Python 3.10+ (verified on 3.13), Node.js (verified on 26 LTS), Docker Desktop, Git.

## Setup (PowerShell, from the repository root)
```powershell
python scripts\setup_venv.py
```
```powershell
if (-not (Test-Path config\.env)) { Copy-Item config\.env.example config\.env }
```
```powershell
npm.cmd --prefix frontend ci
```
API keys in `config/.env` can stay empty until the phase that uses them. Never commit `config/.env`.

## Run
Start the sandbox database (Docker Desktop must be running). Every `docker compose` command needs `--env-file config/.env`:
```powershell
docker compose --env-file config/.env up -d --wait db
```
Create or rebuild the synthetic data. This starts the database if needed, and **deletes and recreates everything in the sandbox schema `ops`**:
```powershell
.\.venv\Scripts\python.exe scripts\seed_db.py
```
Start the API at http://localhost:8000/api/health:
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --app-dir backend
```
In a second terminal, start the UI at http://localhost:5173:
```powershell
npm.cmd --prefix frontend run dev
```

## Use the UI
Start the API (above) and the UI (`npm.cmd --prefix frontend run dev`), then open http://localhost:5173. Submit an email, watch the live step log, review the values, flags, script and checks, then approve, edit, reject or request a clarification. The History page lists every request with its package. To try the UI **without spending credits**, start the fake-Claude API and the matching UI (ports 8001 and 5174):
```powershell
.\.venv\Scripts\python.exe scripts\dev_api_fake.py --port 8001
npm.cmd --prefix frontend exec vite -- --config vite.fake.config.ts
```
Then open http://localhost:5174 and submit one of the sample emails in `data/emails/`.

## API
With the API running (command above), open http://127.0.0.1:8000/docs. Submit with `POST /api/requests`, watch `GET /api/requests/{id}/events`, decide with `POST /api/requests/{id}/review`, download with `GET /api/requests/{id}/package`. The API is local only and has no login. Without `ANTHROPIC_API_KEY` it starts but refuses submissions (503). Langfuse and Teams stay off until their keys are set in `config/.env`; try them with one test message each (nothing is sent without the flag):
```powershell
.\.venv\Scripts\python.exe scripts\check_integrations.py --langfuse
.\.venv\Scripts\python.exe scripts\check_integrations.py --teams
```

## See how an email is parsed
Shows the text, headers and verified images the agent would receive, and saves the images under `data/runs/dev-parse/`:
```powershell
.\.venv\Scripts\python.exe scripts\parse_email.py data\emails\E02_three_cases_blurred.eml
```
Works for `.eml` and `.msg` files.

## See the SQL for a sample
Builds the script from a golden answer (no Claude call, no credits), runs the safety checks and tries it on the sandbox. The trial always ends in a rollback.
```powershell
.\.venv\Scripts\python.exe scripts\show_sql.py E02
```
Re-seed first (`scripts\seed_db.py`) if the sandbox was created before Phase 4, so the schema carries the sandbox marker.

## Run the whole graph
Runs a sample email through every step, pauses for review, applies a decision and writes the package under `data/runs/dev-graph/`. Claude is replaced by a fake that answers with the golden answers, so **nothing is sent and no credits are spent**:
```powershell
.\.venv\Scripts\python.exe scripts\run_graph.py E02 --decision approve
```
Other decisions: `reject`, `clarify`, `edit` (changes the new status to LOST, then approves). Use `E03` with `clarify` for an unknown request. `--no-sandbox` swaps the database for a stand-in. `--live` uses real Claude and spends credits.

## Evaluate the Claude steps
Dry run: shows exactly what would be sent and how many calls. **No network, no cost.**
```powershell
.\.venv\Scripts\python.exe scripts\eval_llm.py --dry-run
```
Live run: calls Claude on the five sample emails and scores the answers against `data/expected/`. **This spends API credits.** Add `--price-in` and `--price-out` (US dollars per million tokens) to see a cost estimate; prices are not built in.
```powershell
.\.venv\Scripts\python.exe scripts\eval_llm.py --live --model claude-sonnet-5-5 --repeat 3
```
Email text and screenshots are sent to Anthropic's API, so only synthetic data belongs in this project.

## Checks
```powershell
.\.venv\Scripts\python.exe -m pytest
```
Database tests (after seeding):
```powershell
.\.venv\Scripts\python.exe -m pytest -m db
```
```powershell
.\.venv\Scripts\python.exe -m ruff check backend data/tools
```
```powershell
.\.venv\Scripts\python.exe -m ruff format --check backend data/tools
```
```powershell
npm.cmd --prefix frontend run build
```

## Safety guarantees in place so far
- Configuration refuses any database host other than `localhost`, `127.0.0.1` or the Compose service `db`, and refuses connection strings in the database name or user.
- The database port is bound to `127.0.0.1` only.
- Claude only fills values into an approved structure; it never writes SQL. Its answer must come through one structured tool (a reply without it is repaired once), is treated as untrusted, and checked by code: wrong formats, low confidence, duplicate or missing rows, impossible status changes and text-versus-image conflicts are **flagged for the reviewer**, never silently fixed. Only code sets flags, never the model. The email is sent inside marked data tags and the sender cannot close them.
- Text that tries to instruct an AI ("ignore all previous rules", SQL in a request) raises a warning flag for the reviewer, from Claude's own report (which can see images) and from an independent scan of the email text. It is a warning, not a block, and the scan can miss reworded or disguised attacks.
- Email input is treated as hostile: the real image format is read from the bytes (PNG and JPEG only), images are re-saved as plain PNG without metadata and named by a counter, hidden HTML and invisible characters are removed, and size limits apply. A test mutates sample emails hundreds of times and requires a clean refusal, never a crash.
- The app's database role can read the sandbox tables and update only three chargeback columns. It cannot insert, delete or change the schema. It **can** commit an allowed update, so the sandbox runner owns the transaction: it never sends COMMIT, always rolls back, and re-reads the rows to prove nothing changed. It also refuses to run unless the connection is the configured sandbox login on a database carrying the sandbox marker.
- SQL is rendered by code from a template; no email text ever enters a script. A strict checker (allow-list of SELECT, UPDATE, BEGIN, ROLLBACK; key-based WHERE; a guard value on every row; exact row counts) must pass before the sandbox is touched, and is tested with an attack matrix and a mutation fuzz test.
- The graph pauses at `interrupt()`; only an approved decision for a script whose checks and sandbox trial passed writes the package. Failed, invalid or over-limit decisions leave the run waiting.
- `RequestState.can_approve` requires passing static and sandbox reports for exactly the current SQL. `passed` is computed from the evidence and cannot be set by input.
- An `ExecutionReport` can only be built for an approved script with passing checks.

- The API is meant for 127.0.0.1 and trusts nothing from the client: uploads are size-capped and re-identified from bytes, run IDs are validated, approval is refused (409) unless the checks passed, and the decision time is set by the server. The Teams address is read from the environment only and never returned. Langfuse never receives images or SQL; Langfuse and Teams outages never fail a run.

## Documentation
- [CLAUDE.md](CLAUDE.md): rules and conventions
- [Project spec](docs/ScriptSmith_Human-Supervised_AI_Agent.docx): the original brief
- [ARCHITECTURE.md](docs/ARCHITECTURE.md): design and code structure
- [IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md): phased roadmap
- [PHASE0_PLAN.md](docs/PHASE0_PLAN.md): Phase 0 tasks and exit criteria
- [PHASE1_PLAN.md](docs/PHASE1_PLAN.md): Phase 1 first-slice plan
- [PHASE6_PLAN.md](docs/PHASE6_PLAN.md): Phase 6 API, events, audit, tracing, notifications
- [PHASE7_PLAN.md](docs/PHASE7_PLAN.md): Phase 7 reviewer UI
- [PHASE6_API_TEST_GUIDE.pdf](docs/PHASE6_API_TEST_GUIDE.pdf): how to try the API by hand
- [Expected answers](data/expected/README.md): how extraction will be scored
