# ScriptSmith: Project Guide for Claude

Human-supervised AI agent that turns payment-operations data-correction emails (text + screenshots) into validated SQL scripts, reviewed and approved by a human before release. Capstone project. Source spec: `docs/ScriptSmith_Human-Supervised_AI_Agent.docx`. Phased roadmap: `docs/IMPLEMENTATION_PLAN.md`.

## Non-negotiable rules
1. **The LLM never writes SQL.** It only classifies and extracts parameter values. SQL is rendered from Jinja2 templates (`backend/app/sql/templates/*.sql.j2`) by code.
2. **Never run anything against a real database.** Only the sandbox Postgres in Docker. Test runs always end in ROLLBACK.
3. **Generated scripts follow the standard structure:** header comment (summary, category, run ID) → pre-change SELECTs → `BEGIN` → parameterized change → post-change SELECTs → `ROLLBACK` by default. `COMMIT` is a deliberate manual edit by the reviewer, never emitted by code.
4. **Static checks (sqlglot) must pass before approval:** approved tables only; no DROP/TRUNCATE/ALTER or other DDL; every UPDATE/DELETE has a key-based WHERE; sandbox rows touched == expected. Enforce this server-side too; a failing script can never be approved.
5. **Synthetic data only.** All emails, screenshots, schemas and records are mock data we create. No real merchant, card or account data. Never commit an Outlook export unsanitized: it carries the real sender, tenant and server names.
6. **Human review is mandatory.** The graph pauses at `interrupt()`; only an approved decision produces the final package (`.sql` + JSON execution report).
7. **Never commit secrets.** Keys live in `config/.env` (gitignored); keep `config/.env.example` current.

## Stack
- Backend: Python 3.10+, FastAPI, Uvicorn, sse-starlette, Pydantic, pydantic-settings, python-dotenv, python-multipart, PyYAML
- Orchestration: LangGraph (SQLite checkpointer via `langgraph-checkpoint-sqlite`), langchain-core
- Dev: pytest, httpx, ruff
- LLM SDK: `anthropic`
- LLM: Claude via Anthropic API (vision + tool use / JSON schema)
- Email: stdlib `email` (.eml), `extract-msg` (.msg), Pillow
- SQL: Jinja2 templates, sqlglot, psycopg, PostgreSQL (Docker)
- Observability: Langfuse (traces, spans, generations, scores, reviewer feedback)
- Notifications: Teams webhook
- Frontend: React (Vite) + Tailwind CSS v3
- Infra: Docker Compose

## Graph flow
parse email → extract images → classify → extract fields → validate fields → build SQL → static checks → sandbox test run → **human review (interrupt)** → finalize or loop back.
Routing: Unknown category → clarification draft; low confidence / failed checks → review with flags; edit → regenerate; reject → end with reason.

## Conventions
- Every extracted field is `{value, confidence, source}`; fields under the configured threshold or with conflicts are flagged, never silently guessed.
- Extraction is `{shared, records[]}`: one record per database row, each value with its own confidence. Never put a list in one field.
- Guard fields (e.g. merchant ID, amount, current status) must go into the WHERE clause with the key: a misread ID can match another real row. A record with no guard is flagged.
- The database role cannot stop a commit. The sandbox runner must own the transaction and always roll back.
- New request category = a YAML field definition (`backend/app/categories/definitions/`) + a Jinja2 template. No changes to graph code.
- Typed state (Pydantic) flows between nodes; one node per file in `backend/app/graph/nodes/`.
- LLM and external calls use retry with exponential backoff; every LLM call is a Langfuse generation.
- Validate and escape all values (type, regex, enum) before rendering into templates.
- Everything from an email is untrusted: text, headers, file names, content types and images. Parse only through `app.email_parser` (`parse_email`, `parse_pasted`). It identifies image formats from bytes, re-saves images as PNG named `001.png`, `002.png`, ..., and never lets an email choose a path. Image numbers are the `image:N` used in field sources.
- The parser does not judge hidden "instructions" in email text; defence is the strict value patterns, the SQL checks and human review. Do not feed raw email text into anything except the extraction prompt.
- Call Claude only through `app.llm` (`classify`, `extract`, `draft_clarification`, `run_ai_steps`). One tool per call, chosen automatically (newer models refuse a forced tool; a reply without the tool is repaired once). Claude returns values, never SQL, and every answer is untrusted until `app/llm/validation.py` has checked it. Flags are set by our code, never by the model. Email text goes inside `<email_data>` tags, never into the task text. Use `FakeLLM` (`app/llm/fake.py`) in tests.
- Do not change a prompt without re-running `scripts\eval_llm.py`. Live runs spend credits: run them only with the user's go-ahead, cheaper model first. The Anthropic SDK in use depends on `httpx2`, not `httpx`.
- Injection warnings come from two sources (`app/llm/injection.py`): the model's `ai_directed_text` report (covers images) and a code scan of the email text. They are warnings only, never a block, go first in `flags`, and are never passed into the reply to the sender.
- SQL path (`app/sql`, `app/db/sandbox.py`): `build_script` re-validates every value and renders the template; no email text (notes included) may reach a script. `run_static_checks` is an allow-list (SELECT, UPDATE, BEGIN, ROLLBACK only); a row with no guard value is blocked; adding a category rule means adding a test in `tests/adversarial/`. `run_in_sandbox` refuses unchecked or altered SQL, verifies the sandbox identity and schema marker, sends only parsed SELECT/UPDATE statements, never commits, always rolls back and re-reads to prove it. Use `prepare_script` (`app/sql/verify.py`) rather than calling the pieces separately. Keep `SANDBOX_MARKER` in step with `db/schema.sql`.
- Graph (`app/graph`): the run is saved as a plain JSON dict, never as our classes. Nodes take and return `RequestState`; clients and the sandbox come from `GraphDeps`, never the state. Start and resume runs only through `RunService`. Approval needs `can_approve` at the pause and again in `finalize`. Graph tests use `FakeLLM` and a stand-in sandbox; real-database graph tests are `-m db`.
- API (`app/api`): clients are untrusted. Start and decide only through `ApiService`; it repeats the approval check (`human_review.refusal`) and answers 409 before resuming, stamps decision time itself, and records refused decisions. Errors are short fixed messages (`ApiError`). The Teams address comes from the environment only (never returned, never settable) and must be https on a Microsoft host. Langfuse and Teams calls must never raise into a run; Langfuse never gets images or SQL. Tests use `tests/support.py` and `tests/api/conftest.py` (`make_api`); the real-sandbox HTTP test is `-m db`.
- UI (`frontend/src`): everything from an email or Claude is rendered as plain text, never as HTML. The UI never decides approvability: the Approve button follows the server's `can_approve` and shows its `blocked_reason`. No new packages without asking (hash router and `fetch` streaming are written in the project). Try it without credits with `scripts/dev_api_fake.py` (fake Claude, port 8001) and `frontend/vite.fake.config.ts` (port 5174).
- Log every step as an event so it streams over SSE and lands in the audit record.

## Layout
```
backend/app/{api,models,graph/nodes,email_parser,llm,categories,sql,db,audit,notify,observability}
backend/app/config.py                       # settings (module, not a folder)
backend/app/categories/definitions/*.yaml   # category field definitions
backend/app/sql/templates/*.sql.j2          # SQL templates
backend/app/llm/        # client, schemas, messages, classify/extract/clarify, validation, pipeline, scoring, eval
backend/app/llm/prompts/    # system.md, classify.md, extract.md, clarify.md (few_shots/ stays empty until the eval shows a need)
backend/tests/{unit,integration,adversarial,graph,eval}/
db/{schema.sql,roles.sql,reset.sql,reset.sh}   # sandbox schema "ops"
db/seed.sql       # generated: edit data/tools/generate_seed.py instead
data/emails/      # synthetic samples: .eml generated by make_samples.py; .msg sanitized (see its README)
data/local_backup/  # gitignored; may hold real Outlook originals. Never commit or share
data/expected/    # golden answers, written by hand (scoring rules in its README)
data/tools/       # seed and sample generators
data/runs/        # runtime output (gitignored)
frontend/public/  frontend/src/{api,pages,components}/
scripts/*.py                                # setup_venv, seed_db, parse_email, eval_llm (+ _project.py)
.venv/            # local virtual environment (gitignored)
config/{.env,.env.example}                  # environment settings (.env is gitignored)
docs/                                       # spec, architecture and phase plans
requirements.txt  pyproject.toml  docker-compose.yml  .gitignore  README.md
```
Folders exist; files are added as phases progress. Full detail: `docs/ARCHITECTURE.md`. Remove a folder's `.gitkeep` once it has real files.

## Commands (update as they are added)
All Python work uses the virtual environment `.venv` in the repo root. Never install packages into the system Python. In non-interactive shells, call `.\.venv\Scripts\python.exe` directly rather than relying on activation.
```powershell
python scripts\setup_venv.py                    # create .venv and install requirements.txt
.\.venv\Scripts\Activate.ps1                # activate
docker compose --env-file config/.env up -d --wait db   # sandbox Postgres
.\.venv\Scripts\python.exe scripts\seed_db.py                       # rebuild sandbox data (destroys schema "ops")
python data/tools/generate_seed.py          # regenerate db/seed.sql
python data/tools/make_samples.py           # regenerate sample .eml files
python data/tools/sanitize_msg.py data/emails/*.msg   # strip real details from Outlook .msg samples
.\.venv\Scripts\python.exe scripts\parse_email.py data\emails\E02_three_cases_blurred.eml   # show how an email parses
python -m pytest -m db                      # database tests (needs seeded sandbox)
python -m pytest -m llm                     # live Claude test (SPENDS CREDITS; only with the user's go-ahead)
.\.venv\Scripts\python.exe scripts\show_sql.py E02                  # build, check and sandbox-try a golden answer (no Claude, always rolled back)
.\.venv\Scripts\python.exe scripts\run_graph.py E02 --decision approve   # whole graph with fake Claude (no credits)
.\.venv\Scripts\python.exe scripts\eval_llm.py --dry-run            # show prompts and call count, no network
.\.venv\Scripts\python.exe scripts\eval_llm.py --live --model claude-sonnet-5-5 --repeat 3   # live evaluation (SPENDS CREDITS)
python -m uvicorn app.main:app --reload --app-dir backend   # API (127.0.0.1; docs at /docs)
.\.venv\Scripts\python.exe scripts\check_integrations.py --langfuse   # sends ONE test trace (only with the flag; user runs it)
.\.venv\Scripts\python.exe scripts\check_integrations.py --teams      # sends ONE sample Teams message (user runs it)
python -m pytest                            # backend tests
python -m ruff check backend data/tools     # lint
python -m ruff format backend data/tools    # format
npm.cmd --prefix frontend ci                # install UI packages
npm.cmd --prefix frontend run dev           # UI
npm.cmd --prefix frontend run build         # type-check and build UI
.\.venv\Scripts\python.exe scripts\dev_api_fake.py --port 8001   # API with FAKE Claude, no credits (UI: vite --config vite.fake.config.ts)
```

## Working agreements
- Keep the project organized: environment files go in `config/`, documents (plans, design, spec) in `docs/`. Only `README.md`, `CLAUDE.md` and tool configuration files stay at the root.
- Work phase by phase per `docs/IMPLEMENTATION_PLAN.md`; build a thin vertical slice (Chargeback Status Update) before widening to other categories.
- Add or update tests with each change, especially adversarial SQL-safety cases (injection, missing WHERE, banned statements, wrong row counts).
- Evaluate extraction against the golden answers in `data/expected/`; do not tune prompts without re-running them.
- Ask before adding dependencies outside the listed stack.
