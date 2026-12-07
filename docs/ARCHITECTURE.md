# ScriptSmith: Architecture and Code Structure

## 1. System context

```
 Ops analyst ──email(.eml/.msg)/paste──┐
                                       ▼
┌──────────────┐  REST + SSE  ┌─────────────────────────────────────────────┐
│ React UI     │◄────────────►│ FastAPI backend                             │
│ (Vite+TW)    │              │  api ─► RequestService ─► LangGraph runtime │
│ intake       │              │                              │              │
│ live log     │              │   nodes: parse, images, classify, extract,  │
│ review       │              │   validate, build_sql, static_checks,       │
│ templates    │              │   sandbox_test, human_review, finalize      │
│ history      │              └───┬──────────┬──────────┬──────────┬────────┘
└──────────────┘                  │          │          │          │
                                  ▼          ▼          ▼          ▼
                          Claude API     Sandbox     Langfuse   Teams webhook
                          (vision +      Postgres    (traces,   (notifications)
                          tool use)      (Docker)    scores)
                                  │
                       App state: SQLite (LangGraph checkpointer + requests/audit tables)
                       Files: data/runs/<run_id>/ (email, images, .sql, report.json)
```

Trust boundaries:
- **LLM** → untrusted producer of *values only* (validated by Pydantic + per-field regex/enum rules).
- **Code** → sole author of SQL (Jinja2 templates).
- **Sandbox DB** → only DB the system can reach, via a restricted role, always rolled back.
- **Human** → the only path to "approved".

## 2. LangGraph workflow

```
START
  │
parse_email ─► extract_images ─► classify ──(Unknown)──► draft_clarification ─► END
                                    │
                                    ▼
                              extract_fields ─► validate_fields
                                                     │
                                                     ▼
                                                 build_sql ─► static_checks ─► sandbox_test
                                                                                   │
                                                                                   ▼
                                                                         human_review  (interrupt)
                                     ┌───────────────┬───────────────────┬─────────────┴──────────┐
                                  approve          edit_fields          reject            request_clarification
                                (only if checks   (loop back to         (record reason,   (draft_clarification,
                                 + sandbox OK)     validate_fields)      END)              notify, END)
                                     │
                                  finalize ─► END  (package: .sql + report.json, Teams "approved")
```

**Diagram of the implemented graph** (generated from the compiled graph; the "run failed, so end" exit that every step has is left out):

```mermaid
flowchart TD
    S([start]) --> parse_email --> extract_images --> classify
    classify -->|unknown type| draft_clarification
    classify --> extract_fields
    extract_fields -->|no rows| draft_clarification
    extract_fields --> build_sql
    build_sql --> static_checks --> sandbox_test --> prepare_review --> human_review
    human_review -->|approve, only if checks passed| finalize --> E([end])
    human_review -->|edit| apply_edits --> validate_fields --> build_sql
    human_review -->|clarify| draft_clarification --> E
    human_review -->|reject| E
    human_review -->|refused or invalid decision| prepare_review
```

- **State** (`RequestState`, Pydantic): `run_id, email, images[], classification, extraction{shared, records[]}, flags[], sql, static_report, sandbox_report, review{decision, reviewer, edits, reason, ts}, clarification_draft, status, events[]`.
- **Routing** is conditional edges: unknown category → clarification; low confidence or failed checks → still go to review, with flags (approval disabled if checks failed).
- **Checkpointer** (SQLite) persists state at each node so the paused review survives restarts. Resume with `Command(resume=decision)`.
- Each node: emits an event (→ SSE + audit), opens a Langfuse span, retries transient failures with exponential backoff.

## 3. Component responsibilities

| Component | Responsibility |
|---|---|
| `email_parser` | .eml/.msg/pasted → `ParsedEmail`: clean text and headers, verified PNG images (inline + attached), skipped parts and warnings. Treats everything as untrusted. |
| `llm` | Claude client (one tool per call with automatic choice, thinking off, SDK retries, token and latency records); schemas built from category YAML; prompts; `classify`, `extract`, `draft_clarification`; deterministic `validation`; `run_ai_steps`; `scoring` and the `eval` runner. Claude returns values only, and everything it returns is untrusted until validated. |
| `categories` (YAML) | Per-category fields, types/regex, approved tables, expected row-count rule, template name |
| `sql.renderer` | Jinja2 render of the standard safe structure from validated params |
| `sql.checks` | sqlglot rules: approved tables, banned statements, key-based WHERE, ROLLBACK present / COMMIT absent |
| `db.sandbox` | Restricted connection; run script in a transaction, snapshot before/after, count rows, rollback |
| `audit` | Run records, reviewer decisions, edits, report.json, package builder |
| `notify` | Teams webhook messages (pending / approved / rejected / clarification) |
| `observability` | Langfuse trace/span/generation/score/feedback helpers |
| `api` | REST, SSE stream, review submission; server-side approval guard |
| `frontend` | Intake, live log, review screen, template library, history |

## 4. Key data contracts

```python
# Implemented in backend/app/models/ (the code is authoritative)
class FieldValue(BaseModel):
    value: str | int | None      # no floats: amounts are strings, parsed as Decimal
    confidence: float            # 0..1
    source: str                  # "image:2", "text:L14-16"
    flagged: bool = False        # below threshold, conflicting, or unreadable
    note: str | None = None

class ExtractedData(BaseModel):
    shared: dict[str, FieldValue]          # applies to every record, e.g. new_status
    records: list[dict[str, FieldValue]]   # one per row to change, each with own confidence

class FieldEdit(BaseModel):                # reviewer edits; records are not added or removed
    record: int | None                     # 0-based; None = shared value
    field: str
    value: str | int

class Classification(BaseModel):
    category: str                # includes "unknown"
    confidence: float
    explanation: str

class CheckResult(BaseModel):
    rule: str; passed: bool; detail: str

class StaticReport(BaseModel):
    sql_sha256: str; checks: list[CheckResult]   # passed is computed

class SandboxReport(BaseModel):
    sql_sha256: str; expected_rows: int; actual_rows: int   # passed is computed
    before: list[dict]; after: list[dict]; error: str | None
```
Approval requires both reports to pass **and** their `sql_sha256` to match the current SQL.

Category YAML (abridged; real files are in `backend/app/categories/definitions/`, schema in `categories/definition.py`):
```yaml
name: chargeback_status_update
template: chargeback_status_update.sql.j2
approved_tables: [ops.chargebacks]
record_fields:
  - {name: case_id, type: string, role: key, column: case_id, required: true, pattern: 'CB-[0-9]{6}'}
  - {name: merchant_id, type: string, role: guard, column: merchant_id, pattern: 'MRC-[0-9]{6}'}
shared_fields:
  - {name: new_status, type: enum, role: change, column: status, required: true, values: [OPEN, REPRESENTMENT, WON, LOST]}
expected_rows: record_count     # a named rule; nothing from YAML is evaluated
```
- **Roles:** `key` identifies the row; `guard` must also match it, so a misread ID that hits another real row changes nothing; `change` is written.
- Every string field needs a pattern, so free text can't be declared.

**SQL generation and checking (Phase 4, implemented):**
- `sql/builder.py` renders the script from the category's Jinja2 template. Every value is re-validated against its field format first, identifiers come only from the YAML, and no email text (not even notes) reaches the script. One UPDATE per record; its WHERE is the key plus every guard value present.
- `sql/checks.py` parses the script with sqlglot and applies an allow-list (only SELECT, UPDATE, BEGIN, ROLLBACK) through 12 rules: ascii_and_size, parses, allowed_statements, transaction_shape, statement_order, approved_tables, select_shape, update_set_clause, where_key_based, guard_present (a row with no guard is blocked), row_count_matches, header_run_id. Each rule reports on its own; the report carries the SQL's SHA-256.
- `db/sandbox.py` runs a checked script. It refuses unchecked or altered SQL, proves it is the sandbox (configured login, not a superuser, schema marker `scriptsmith synthetic sandbox` set by `db/schema.sql`), sends only the parsed SELECT/UPDATE statements inside a transaction it owns (never the script's BEGIN/ROLLBACK, never COMMIT), requires each UPDATE to touch exactly one row, always rolls back, then re-reads the rows to prove nothing changed.
- `sql/verify.py` (`prepare_script`) chains build, checks and sandbox; the sandbox is only reached when the checks pass. `scripts/show_sql.py E02` shows the result for a golden answer (no Claude call).
- Residual risks: sqlglot may read SQL differently from PostgreSQL (mitigated by the allow-list, ASCII-only text, a token-level check that BEGIN/ROLLBACK carry no options, and column-level database privileges); the executed text is regenerated from the parse (`now()` becomes `CURRENT_TIMESTAMP`), while the SHA-256 covers the displayed script.

**Workflow (Phase 5, implemented):** `graph/builder.py` wires the nodes in the diagram above; `graph/runner.py` (`RunService`) starts runs (`start_file`, `start_pasted`), resumes them with a `ReviewDecision` and reads state. The run is saved in SQLite (`data/app.sqlite`, thread id = run id) as plain JSON. A `prepare_review` node saves the `awaiting_review` status, then `human_review` calls `interrupt()`. Approval is refused unless `RequestState.can_approve` holds for exactly the current SQL; `finalize` checks again and builds the `ExecutionReport` before `audit/package.py` writes `package/<run_id>.sql` and `report.json`. Edits re-validate, rebuild and re-check the script (limit 10). Errors end the run as `failed` with a safe message; nothing from the email or the script is put in an event.

## 5. API surface

Implemented in `backend/app/api/`. All paths are under `/api`; the server is meant to listen on 127.0.0.1 only and has no login (the reviewer types a name).

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/requests` | Multipart: `file` (.eml/.msg) or `text` + `images[]`, optional `category`. Answers 202 with `run_id`; the graph runs in a worker thread (503 without an Anthropic key, 413/422 for bad uploads) |
| GET | `/api/requests` | History: `status`, `limit`, `offset` |
| GET | `/api/requests/{id}` | Full state: flags, extraction, SQL, both reports, review payload, `can_approve` |
| GET | `/api/requests/{id}/images/{n}` | The verified PNG; `n` must be an existing image number |
| GET | `/api/requests/{id}/events` | SSE: replays stored events, follows new ones, closes on a terminal status. Resume with `Last-Event-ID` or `?after=`; `?follow=false` replays only |
| POST | `/api/requests/{id}/review` | `approve` / `edit` / `reject` / `clarify`. Same refusal check as the graph (`human_review.refusal`): 409 when not waiting, busy, or approval/edit refused (recorded as a refused decision). The server stamps the decision time |
| GET | `/api/requests/{id}/package` (+ `/sql`, `/report`) | Zip or single file; 404 unless the run is approved |
| GET | `/api/templates` | Categories: fields, roles, target table |
| GET, PUT | `/api/config` | Threshold (0-1, new runs) and Teams on/off. The Teams address is never returned or settable |

### Supporting pieces
- **Audit store** (`app/audit/store.py`, SQLite WAL, `data/app.sqlite`): tables `requests`, `events`, `decisions`, `settings`. Short-lived connection per call so any thread can write. It never holds SQL or email text. Runs left `processing` by a crash are marked failed at startup.
- **ApiService** (`app/api/service.py`): executor-based background runs, a per-run busy lock, notifications on status transitions only (an edit loop does not repeat "review pending").
- **Tracing** (`app/observability/langfuse_utils.py`): a no-op without keys. One trace per run (id derived from the run id), a span per graph node, one generation per Claude call (via `TracingClient`), scores for flags, confidence, checks, sandbox and the reviewer's decision. Content (email text, values, Claude's answers) goes only when `LANGFUSE_CAPTURE_CONTENT` is true; images and SQL never go. Errors are swallowed.
- **Teams** (`app/notify/teams.py`): Adaptive Card with run id, category, rows, flag count, status and a link. No email text or SQL. https and an allow-list of Microsoft hosts; retries with backoff; failure never affects a run.

### UI (Phase 7)
`frontend/src`: `api/` (typed client, SSE reader), `router.ts` (hash routes `#/new`, `#/requests`, `#/requests/:id`, `#/templates`), `hooks.ts` (`useRun`: detail plus step log, live while the run is active; `usePreviousSql` for the before/after diff), `pages/` (Intake, Run, History, Templates + settings) and `components/`. The Run page shows a live log while processing, the review screen while awaiting review (email and images, flags, editable values, script, diff, checks, decision bar), and a result view afterwards. The server stays the authority: the UI only displays `can_approve` and `blocked_reason`.

## 6. Code structure

```
claude-bitwise-capstone-project/
├── CLAUDE.md  README.md
├── docker-compose.yml  pyproject.toml  .gitignore  .gitattributes
├── config/
│   ├── .env.example
│   └── .env                       # local secrets (gitignored)
├── docs/                          # spec, ARCHITECTURE, IMPLEMENTATION_PLAN, phase plans
├── requirements.txt                   # runtime + dev dependencies, in sections
├── .venv/                             # local virtual environment (gitignored)
├── scripts/setup_venv.py
├── backend/
│   ├── Dockerfile
│   ├── app/
│   │   ├── main.py                    # FastAPI app factory, routers, lifespan (graph + checkpointer)
│   │   ├── config.py                  # pydantic-settings: env vars, threshold, paths
│   │   ├── api/
│   │   │   ├── requests.py            # create/list/get/review/package
│   │   │   ├── events.py              # SSE stream
│   │   │   ├── templates.py           # template library
│   │   │   └── deps.py                # DI: graph, db, services
│   │   ├── models/
│   │   │   ├── state.py               # RequestState
│   │   │   ├── fields.py              # FieldValue, Classification
│   │   │   └── reports.py             # CheckResult, SandboxReport, ReviewDecision, ExecutionReport
│   │   ├── graph/
│   │   │   ├── builder.py             # StateGraph wiring + conditional edges + checkpointer
│   │   │   ├── routing.py             # route_after_classify / validate / review
│   │   │   ├── events.py              # emit_event helper (audit + SSE bus)
│   │   │   └── nodes/
│   │   │       ├── parse_email.py
│   │   │       ├── extract_images.py
│   │   │       ├── classify.py
│   │   │       ├── extract_fields.py
│   │   │       ├── validate_fields.py
│   │   │       ├── build_sql.py
│   │   │       ├── static_checks.py
│   │   │       ├── sandbox_test.py
│   │   │       ├── human_review.py    # interrupt() + decision handling
│   │   │       ├── draft_clarification.py
│   │   │       └── finalize.py
│   │   ├── email_parser/
│   │   │   ├── parse.py               # entry points: parse_email, parse_pasted
│   │   │   ├── eml.py  msg.py  pasted.py   # readers
│   │   │   ├── images.py  text.py     # image verification/storage; text and header cleaning
│   │   │   ├── limits.py  parts.py  errors.py  __main__.py   # limits, reader output, error, dev tool
│   │   ├── llm/
│   │   │   ├── client.py  errors.py   # Anthropic wrapper (forced tool, SDK retries, usage); error types
│   │   │   ├── schemas.py             # tool JSON schemas built from category YAML
│   │   │   ├── messages.py  images.py # prompt/message building (data tags, labelled images); image prep
│   │   │   ├── classify.py  extract.py  clarify.py  structured.py   # the AI steps; one repair retry
│   │   │   ├── validation.py          # deterministic checks; only code sets flags
│   │   │   ├── injection.py           # warnings for text aimed at an AI (model report + text scan)
│   │   │   ├── pipeline.py            # run_ai_steps: classify, extract, clarify when needed
│   │   │   ├── scoring.py  eval.py  fake.py   # scoring, evaluation runner, offline fake Claude
│   │   │   └── prompts/               # system.md, classify.md, extract.md, clarify.md, few_shots/
│   │   ├── categories/
│   │   │   ├── loader.py              # load + validate YAML into CategoryDef
│   │   │   └── definitions/*.yaml     # 5 categories (+ unknown handled in code)
│   │   ├── sql/
│   │   │   ├── renderer.py            # Jinja2 env (StrictUndefined), escaping filters
│   │   │   ├── checks.py              # sqlglot rule engine
│   │   │   └── templates/*.sql.j2     # + _base.sql.j2 (standard safe structure)
│   │   ├── db/
│   │   │   ├── sandbox.py             # restricted connection, run-and-rollback, snapshots
│   │   │   └── app_store.py           # SQLite: requests/audit tables
│   │   ├── audit/
│   │   │   ├── recorder.py            # decisions, edits, timestamps
│   │   │   └── package.py             # builds .sql + report.json after approval
│   │   ├── notify/teams.py
│   │   └── observability/langfuse_utils.py   # trace/span/score/feedback helpers
│   └── tests/
│       ├── unit/ (parser, validators, renderer, checks)
│       ├── adversarial/ (injection, no-WHERE, DDL, wrong row count)
│       ├── graph/ (routing paths, interrupt/resume with fake LLM)
│       ├── eval/ (run samples vs golden answers → accuracy table)
│       ├── integration/ (real sandbox DB as the restricted role; pytest -m db)
│       └── conftest.py                # FakeLLM, sandbox fixture
├── db/
│   ├── schema.sql  seed.sql           # schema "ops": six tables (seed.sql is generated)
│   ├── roles.sql                      # restricted sandbox role
│   └── reset.sql  reset.sh            # rebuild, run by scripts/seed_db.py
├── data/
│   ├── emails/*.eml (+ a few .msg)    # ≥10 synthetic, ≥4 categories, hard cases
│   ├── expected/*.json                # golden answers
│   ├── tools/                         # generate_seed.py, make_samples.py
│   └── runs/                          # runtime output (gitignored)
└── frontend/
    ├── package.json  vite.config.ts  tailwind.config.js  Dockerfile
    └── src/
        ├── main.tsx  App.tsx  routes
        ├── api/ (client.ts, sse.ts, types.ts)
        ├── pages/
        │   ├── IntakePage.tsx
        │   ├── RunProgressPage.tsx    # live SSE log
        │   ├── ReviewPage.tsx
        │   ├── TemplatesPage.tsx
        │   └── HistoryPage.tsx
        └── components/
            ├── EmailViewer.tsx  ImageGallery.tsx
            ├── FieldsTable.tsx        # confidence highlighting, inline edit
            ├── SqlViewer.tsx  SqlDiff.tsx
            ├── ChecksPanel.tsx  SandboxResults.tsx
            ├── ReviewActions.tsx      # approve / edit / reject / clarify
            └── StatusBadge.tsx  EventLog.tsx
```

## 7. Key flows

**Happy path:** UI POST → API creates run + starts graph (background task) → nodes emit events → SSE streams to UI → graph hits `interrupt()` after sandbox test → status `awaiting_review`, Teams "review pending" → reviewer opens ReviewPage → POST `approve` → API verifies checks+sandbox passed → resumes graph → `finalize` writes package, Langfuse feedback, Teams "approved".

**Edit loop:** reviewer changes a field → `edit` → graph resumes at `validate_fields` with new values (confidence 1.0, source `reviewer`) → rebuild SQL → re-check → re-test → back to review; diff shown against previous SQL.

**Unknown / unclear:** classify returns `unknown` or critical field unreadable → `draft_clarification` lists missing/conflicting details → shown in UI, Teams "clarification sent".

## 8. Design decisions

| Decision | Reason |
|---|---|
| Templates + parameters, never LLM SQL | Auditable, deterministic, injection-resistant |
| Defence in depth on SQL (validate values → render → sqlglot → sandbox row count → human) | A single check can fail; layers catch each other |
| Approval guard enforced in API and in graph | UI cannot bypass safety |
| SQLite for checkpoints/audit; Postgres only for sandbox | Simple local setup; sandbox isolated from app state |
| Categories as YAML + template | New category needs no graph changes |
| SSE over WebSockets | One-way log stream, simple with FastAPI |
| Flags instead of guesses | Low-confidence or conflicting values reach the human highlighted, never auto-resolved |
| Per-run folder `data/runs/<run_id>/` | Reproducible audit package |
