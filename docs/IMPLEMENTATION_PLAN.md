# ScriptSmith: Implementation Plan

Human-supervised AI agent: data-correction email (+ screenshots) → classified, extracted, validated SQL script → human review → approved "ready to run" package + audit record.

**Guiding principles (apply to every phase)**
1. The LLM only picks a category and fills parameters. Code (Jinja2) assembles SQL. The LLM never writes SQL.
2. Nothing runs outside the sandbox DB. A script that fails safety checks can never be approved.
3. All data is synthetic.
4. Every step is traced in Langfuse and logged to the audit record.
5. Build the thinnest end-to-end slice first, then widen (more categories, UI polish, extras).

**Target stack:** Python 3.10+, FastAPI + Uvicorn + SSE, LangGraph (SQLite checkpointer), Claude API (vision + tool use), Pydantic, Jinja2, sqlglot, PostgreSQL in Docker, Langfuse, Teams webhook, React (Vite) + Tailwind v3, Docker Compose.

**Suggested repo layout**
```
backend/app/{api,graph/nodes,llm,email_parser,sql,db,templates,notify,audit,config}
backend/tests/
categories/*.yaml            # field defs, approved tables, row-count rule
templates/*.sql.j2
db/{schema.sql,seed.sql}
data/emails/                 # 10+ synthetic .eml/.msg samples
frontend/src/{pages,components,api}
config/{.env,.env.example}   docs/
docker-compose.yml  README.md
```
(Initial sketch. The current layout is in `ARCHITECTURE.md`.)

---

## Phase 0: Setup and Foundations (Day 1)
**Goal:** Everything installed, accounts ready, skeleton repo runs.
- Install Python, Node, Docker Desktop, Claude Code; create the repo and a `CLAUDE.md` (principles above, conventions, commands).
- Get keys: Claude API, Langfuse Cloud (Hobby), Teams Workflow webhook.
- Scaffold backend (FastAPI health endpoint), frontend (Vite + Tailwind v3), `docker-compose.yml` (Postgres first), `config/.env.example`.
- Define the central **Pydantic models and LangGraph state**: `RequestState` (email, images, classification, fields[value, confidence, source], flags, sql, static_report, sandbox_report, review_decision, status, run_id).

**Exit criteria:** `docker compose --env-file config/.env up` starts the DB; backend `/health` and frontend load; secrets are loaded from `config/.env`.

## Phase 1: Synthetic Data and Sandbox DB (Days 1–2)
**Goal:** Realistic mock world to test against.
- Schema: `merchants, transactions, chargebacks, disputes, reserves, ach_returns` (+ keys/FKs), seed data (hundreds of rows).
- Category definitions (YAML) for 5 categories + Unknown: required fields, types/regex formats, approved tables, expected row-count rule.
- **Sample emails (≥10, ≥4 categories):** include the required hard cases: 1 blurry/partly unreadable screenshot, 1 conflicting values, 1 matching no category; plus one happy-path per category and the "3 case IDs in a grid" example. Generate screenshots with a script (HTML→PNG or Pillow) so they're reproducible; build `.eml` (and a couple of `.msg` if feasible).
- A **golden-answer file** per email (expected category, fields, rows touched) for evaluation later.

**Exit criteria:** DB seeds from one command; all sample emails + expected answers committed.

## Phase 2: Email Intake and Parsing (Day 2–3)
**Goal:** `.eml` / `.msg` / pasted text → clean text + list of images.
- `email_parser`: stdlib `email` for .eml; `extract-msg` for .msg; extract body (plain/HTML→text), headers (from, subject, date), inline (cid) and attached PNG/JPG; normalize/resize with Pillow.
- Unit tests against all sample emails.

**Exit criteria:** every sample email parses to the right text and image count.

## Phase 3: LLM Layer: Classify and Extract (Days 3–5)
**Goal:** Reliable, schema-bound vision calls.
- Claude client wrapper: image + text input, tool-use/JSON-schema output, Pydantic validation, retry with exponential backoff, token/cost/latency capture.
- **Classify**: category + confidence + short explanation; routes to Unknown when unsure.
- **Extract**: per-category schema from YAML → fields each with `value, confidence, source` (image N / text span). Detect conflicts (text vs. image) and unreadable values. Few-shot examples per category; system prompt forbids SQL.
- Optional Tesseract fallback for low-confidence images.
- Evaluate against golden answers; iterate prompts.

**Exit criteria:** ≥ ~90% category accuracy and field accuracy on sample set; blurry and conflicting cases are flagged, not guessed.

## Phase 4: SQL Generation and Safety (Days 5–7)
**Goal:** Deterministic, checkable scripts.
- Jinja2 templates per category with the standard structure: header comment (summary, category, run ID) → pre-change SELECTs → `BEGIN` → parameterized change → post-change SELECTs → `ROLLBACK` (default).
- Strict value escaping/parameter validation (types, regex, allow-listed enums) before rendering.
- **Static checks (sqlglot):** approved tables only; ban DROP/TRUNCATE/ALTER (and other DDL/GRANT); every UPDATE/DELETE has a key-based WHERE; ROLLBACK present, COMMIT absent; single transaction.
- **Sandbox test run:** execute inside a transaction on the sandbox DB, capture before/after snapshots, compare actual vs. expected rows touched, always roll back; use a read/write-limited DB role that only touches the sandbox.
- Adversarial unit tests (injection in field values, missing WHERE, banned statements, wrong row count).

**Exit criteria:** all safe scripts pass; every adversarial case fails with a clear report.

## Phase 5: LangGraph Workflow (Days 7–9)
**Goal:** The full agent with a pausable review step.
- Nodes: parse email → extract images → classify → extract fields → validate fields → build SQL → static checks → sandbox test → **human review (`interrupt()`)** → finalize / loop back.
- Conditional routing: Unknown → clarification draft; low-confidence/failed checks → review with flags (and failed checks block approval); edit → regenerate; reject → end; clarification → draft + end.
- SQLite checkpointer so paused runs survive restarts; resume with the reviewer's decision.
- Per-node event emission (feeds SSE) and error handling.
- **Finalize:** produce `.sql` + JSON execution report (email ref, fields, confidences, SQL, test results, reviewer, timestamps), only after approval.

**Exit criteria:** CLI/script runs email → pause → resume(approve) → package; reject and clarify paths also work.

## Phase 6: API, Observability and Notifications (Days 9–11)
**Goal:** Productize the graph.
- REST: submit request (file upload / pasted text + images, optional category override, threshold config), get state, list history, submit review decision, download package, template library.
- SSE endpoint streaming the live execution log.
- **Langfuse:** one trace per run, a span per node, generations for LLM calls (tokens/cost/latency), scores for confidence and checks, reviewer decision as feedback.
- **Teams webhook:** review pending / approved / rejected / clarification sent, each with a short summary and a link.
- Persist audit records (requests table: status, who/when/what edited/why).
- Server-side guard: approval endpoint refuses when static checks or sandbox test failed.

**Exit criteria:** full flow driven through HTTP; traces visible in Langfuse; Teams messages arrive.

## Phase 7: Frontend (Days 11–15)
**Goal:** Reviewer-grade UI.
- **Intake:** upload .eml/.msg or paste text + images, optional category override.
- **Live progress:** SSE log of steps.
- **Review screen:** email + images side by side; extracted fields with low-confidence/conflict highlights and source references; SQL viewer/diff (before/after edit); validation + sandbox results; actions: Approve, Edit fields (regenerate), Reject (reason), Request Clarification (note, shows drafted email).
- **Template library:** categories, fields, tables, row-count rule.
- **History/audit view:** requests, status, links to reports; download final package.

**Exit criteria:** an entire request handled by a reviewer from the browser only.

## Phase 8: Hardening, Evaluation and Packaging (Days 15–17)
**Goal:** Meet the pass requirements with evidence.
- Run all ≥10 sample emails end to end; compile an eval table (accuracy, flagged items, rows matched).
- Retry/timeout/failure-path tests; confirm no code path can reach a non-sandbox DB or COMMIT.
- Dockerize backend + frontend; `docker compose --env-file config/.env up` brings up the whole system.
- **README** (architecture diagram, setup, env vars, how to add a category = new YAML + template), complete **`config/.env.example`**, glossary, and a demo script following the "3 case IDs, one at 0.62" scenario.
- Record a demo / screenshots, Langfuse trace screenshots.
- Confirm synthetic-data-only.

**Exit criteria:** every "Minimum Pass Requirement" ticked (see checklist below).

## Phase 9: Optional Extras (if time allows)
- MCP filesystem (or Google Drive) intake folder watcher and output folder for approved packages.
- Tesseract fallback if not already done; Bedrock/Vertex/Azure LLM routing; cloud deployment.
- SQL Server variant; extra categories to prove "add a template + YAML, no agent changes".

---

## Pass-requirements checklist
- [ ] ≥1 request email → approved script end to end, with the human review pause
- [ ] Scripts never run outside the sandbox; failed rule checks can never be approved
- [ ] Langfuse traces present
- [ ] README and `config/.env.example` complete
- [ ] Only synthetic data

## Key risks and mitigations
| Risk | Mitigation |
|---|---|
| LLM misreads blurry screenshots | Per-field confidence + source; threshold flagging; Tesseract fallback; reviewer fixes and regenerates |
| LLM injects SQL via field values | Values only; type/regex validation, escaping, sqlglot checks, sandbox row-count test |
| Wrong rows updated | Key-based WHERE required; expected-vs-actual row count; ROLLBACK default |
| Paused review lost on restart | LangGraph checkpointer (SQLite) |
| Scope creep | Vertical slice first (1 category) in Phases 3–7, then add categories via YAML + template |
| Time overrun | Phase 9 items are optional; UI polish after core flow works |

## Recommended build order for the first slice
Chargeback Status Update only: Phase 1 (one category + 3 emails) → 2 → 3 → 4 → 5 → minimal 6/7. Then add the other four categories and the hard-case emails, and finish with Phase 8.
