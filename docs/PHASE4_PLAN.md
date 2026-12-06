# Phase 4 Plan: SQL generation, safety checks and the sandbox test run (chargeback slice)

## Context
Phase 3 turns an email into validated values (`ExtractedData`: shared values plus one record per row, each with confidence and flags). Nothing yet turns those values into SQL or proves the SQL is safe. Phase 4 does that, on the **Chargeback Status Update** slice only: code (Jinja2) renders the script, a strict checker approves or rejects it, and a sandbox runner tries it on the synthetic database and **always rolls back**. Claude never writes SQL, and none of the email's free text ever enters a script.

Your decision: a row with no guard value (merchant, amount or current status) is **blocked**, not allowed with a warning.

**Not in scope:** the other four categories' templates (added with each category), DELETE/INSERT support, the LangGraph nodes and approval workflow (Phase 5), the API and UI (Phases 6-7). No new packages (jinja2, sqlglot and psycopg are installed).

## What the parser research showed (sqlglot 30.35, PostgreSQL dialect)
- `START TRANSACTION` parses as an `Alias`, and `SAVEPOINT`, `SET ROLE`, `DO $$..$$`, `CALL` fall back to a generic `Command`. Only a strict **allow-list** is safe: accept `Select`, `Update`, `Transaction` (BEGIN) and `Rollback`, and reject everything else, including any `Commit`.
- WHERE shapes are distinguishable: `Or`, `Like`, `In`, subqueries, `UPDATE ... FROM`, `WITH`, `RETURNING`, casts and `CASE` all show up as their own nodes. So the WHERE can be an exact whitelist: an AND-chain of `column = literal`.
- Unparseable text raises an error; comment-only or empty text parses to nothing.
- Regenerating a statement for PostgreSQL stays valid (`now()` becomes `CURRENT_TIMESTAMP`; numbers keep their written form).

## 1. Category definition (`categories/definition.py`, `chargeback_status_update.yaml`)
Add `target_table` (must be one of `approved_tables`) and `touch_columns` (columns set to `now()` on every run, here `updated_at`). Checks then read everything they need from the YAML (table, key, guards, change columns), so a new category needs a YAML and a template only. Update `test_categories.py`.

## 2. The builder (`backend/app/sql/builder.py`, `templates/chargeback_status_update.sql.j2`)
`build_script(category, extracted, run_id) -> str`, raising `SqlBuildError(problems)` with safe messages. Refuses when there are no records, more than 50, a required value is missing or `null`, or **any value used fails its field's format** (`FieldDef.accepts`). Flagged values with a valid format still build, so the reviewer can see their effect; approval gating is Phase 5.
- Jinja2 `SandboxedEnvironment`, `StrictUndefined`. Values enter only through filters that re-check them: `sql_text` (quotes, checks a safe character set) and `sql_money` (money format). Table and column names come only from the YAML, through an identifier filter. **No email text appears anywhere, not even in comments**: the header is generated from the category title, counts and run ID.
- Script shape: header comment (run ID, category, row count) -> pre-change SELECT -> `BEGIN;` -> **one UPDATE per record** -> post-change SELECT -> `ROLLBACK;` with a note that COMMIT is a deliberate manual edit.
- Each UPDATE sets only the change values that were stated (an unstated `reason_code` leaves `status_reason` alone, so history is not erased) plus `updated_at = now()`. Its WHERE is the key plus **every guard value present**.
- Output is deterministic, so its SHA-256 is stable.

## 3. The static checker (`backend/app/sql/checks.py`)
`run_static_checks(sql, category, run_id, expected_rows) -> StaticReport` (existing model; carries the SQL's SHA-256). Every rule produces its own `CheckResult`, all are evaluated so the reviewer sees every problem, and details never echo the script.

| Rule | Passes only if |
|---|---|
| `ascii_and_size` | printable ASCII only (blocks look-alike characters), under 100 KB, under 200 statements |
| `parses` | PostgreSQL parse succeeds and finds statements |
| `allowed_statements` | only SELECT, UPDATE, BEGIN, ROLLBACK. Offenders are named (DELETE, DROP, TRUNCATE, ALTER, CREATE, GRANT, COPY, Command, Alias such as START TRANSACTION, COMMIT) |
| `transaction_shape` | exactly one BEGIN, exactly one ROLLBACK as the **last** statement, no COMMIT, nothing after ROLLBACK |
| `statement_order` | pre-change SELECT before BEGIN; UPDATEs inside; post-change SELECT after the last UPDATE |
| `approved_tables` | every table is schema-qualified, unquoted, unaliased, and listed in the category; no JOIN, subquery, CTE, FROM or RETURNING |
| `update_set_clause` | target is the category's table; SET columns are only its change and touch columns; values are literals that pass their field's format (or `now()` for touch columns) |
| `where_key_based` | the WHERE is an AND-chain of `column = literal` only (no OR, NOT, LIKE, IN, ranges, functions, casts, subqueries); it contains the key equality; columns are the key plus guard columns, each once; every literal passes its field's format |
| `guard_present` | each UPDATE has the key **and at least one guard** (your decision) |
| `row_count_matches` | number of UPDATEs equals the expected row count; no row is targeted twice |
| `header_run_id` | the header names this run |

## 4. The sandbox runner (`backend/app/db/sandbox.py`)
`run_in_sandbox(sql, static_report, category, expected_rows) -> SandboxReport`.
- **Refuses** (raises) unless the static report passed and its SHA-256 matches this exact SQL.
- **Proves it is the sandbox** before running anything: the connected user and database equal the configured ones, the role is not a superuser, and schema `ops` carries a marker comment (`db/schema.sql`: `COMMENT ON SCHEMA ops IS 'scriptsmith synthetic sandbox'`). This also defeats libpq environment variables (`PGHOSTADDR`, `PGSERVICE`) silently redirecting the connection.
- Re-parses the script and **runs only what was checked**: SELECTs and UPDATEs, one statement at a time, inside a transaction the runner owns. The script's own BEGIN and ROLLBACK are never sent, and COMMIT cannot occur.
- Captures the pre-change and post-change rows (JSON-safe) and each UPDATE's row count. Every UPDATE must touch exactly 1 row; the total must equal the expected count.
- **Always rolls back**, then re-reads the before-rows in a fresh transaction to **verify nothing changed**; any difference is an error.
- Database errors become a short safe message (error type and PostgreSQL's primary message), never the SQL or values. If the database is unreachable the report fails (`error`), so approval stays impossible.

## 5. Orchestrator and developer tool
- `backend/app/sql/verify.py`: `prepare_script(category, extracted, run_id) -> ScriptResult(sql, build_problems, static_report, sandbox_report)`: build, then static, then sandbox **only if** static passed. The Phase 5 nodes will call this.
- `scripts/show_sql.py E02`: uses the **golden answers** in `data/expected/` (no Claude, no credits) to print the script, each check result, and the sandbox before/after rows. Handy for you to see the output and test by hand.

## 6. Tests
**Builder (unit):** exact expected script for E01, E02 and E04 values; deterministic; any value failing its format is refused; injection strings (`'; DROP`, `--`, `/*`, newline, `$$`, backslash, look-alike Unicode) in every field are refused or can never appear outside their literal; identifiers only from the YAML; email text never appears in the script; no-records, over-limit and missing-value cases.

**Static checker (`backend/tests/adversarial/`):** a valid script passes every rule; then a matrix of attacks, each failing the intended rule: every banned statement above; stacked statements; `ROLLBACK; DELETE ...`; missing, doubled or misplaced BEGIN/ROLLBACK; COMMIT; other tables, unquoted/quoted/unqualified/aliased names, JOIN, FROM, subquery, CTE, RETURNING; missing WHERE, `OR 1=1`, `LIKE '%'`, `IN (...)`, ranges, functions, casts, guard-only WHERE, unknown or repeated columns, column-to-column comparison; SET of the key, `amount`, `merchant_id`, an invalid status, expressions, subqueries; non-ASCII, control characters, NUL, scientific notation, negative numbers; wrong or duplicate row counts; oversized scripts. Plus a **mutation fuzz test** (hundreds of deterministic random edits of a valid script) with an **independent oracle**: a script that still passes must contain only BEGIN, ROLLBACK, SELECT and UPDATE with the key equality in every WHERE; nothing may raise. A script changed after checking no longer matches its SHA-256, so `can_approve` stays false.

**Sandbox runner (`-m db`):** valid scripts for E01, E02, E04 and E05 pass with exactly the expected rows and correct before/after; **the look-alike test**: updating `CB-104278` with the guards of `CB-104218` touches 0 rows, so a misread ID that hits a real row changes nothing and the run fails; wrong merchant, amount or status guards fail; an unknown ID fails; refuses an unchecked or altered script; `commit` is never called (spy) and a second connection sees unchanged data afterwards; privilege errors and timeouts are reported without crashing; a wrong database or missing marker is refused; an unreachable database fails safely.

**End to end:** a `FakeLLM` answer through `run_ai_steps` and `prepare_script` for each sample; no live Claude call, so **no credits are spent in this phase**.

## 7. Docs
`docs/ARCHITECTURE.md` (sql and db sections, the sandbox marker), `CLAUDE.md` (builder and checker rules, runner never commits and verifies the sandbox), `README.md` (status, `show_sql.py`, safety list), `docs/PHASE4_PLAN.md` (copy of this plan plus build notes). Re-seed the sandbox once (`scripts\seed_db.py`, which replaces sandbox data) to add the schema marker.

## Files
New: `backend/app/sql/{builder,checks,verify}.py`, `backend/app/sql/templates/chargeback_status_update.sql.j2`, `backend/app/db/sandbox.py`, `scripts/show_sql.py`, tests in `backend/tests/{unit,adversarial,integration}/`.
Changed: `backend/app/categories/definition.py`, `.../definitions/chargeback_status_update.yaml`, `db/schema.sql`, docs, `pyproject.toml` only if a marker is needed.
Reused: `FieldDef.accepts`, `CategoryDefinition` (`app/categories`), `ExtractedData` (`app/models/fields.py`), `StaticReport`, `SandboxReport`, `sql_digest`, `RequestState.can_approve` (`app/models/`), `Settings` (`app/config.py`), `FakeLLM` and `run_ai_steps` (`app/llm`), golden answers (`data/expected/`).

## Order
1 YAML/definition -> 2 builder + template -> 3 static checker -> 4 adversarial tests and fuzz -> 5 schema marker, reseed, sandbox runner -> 6 DB tests -> 7 orchestrator, `show_sql.py`, end-to-end -> 8 docs and final verification. About two days.

## Verification
```powershell
.\.venv\Scripts\python.exe -m pytest                       # all offline tests incl. adversarial
.\.venv\Scripts\python.exe scripts\seed_db.py              # re-seed (replaces sandbox data)
.\.venv\Scripts\python.exe -m pytest -m db                 # runner + integration tests
.\.venv\Scripts\python.exe -m ruff check backend data/tools scripts
.\.venv\Scripts\python.exe scripts\show_sql.py E02         # see the script, checks and before/after rows
.\.venv\Scripts\python.exe scripts\show_sql.py E04
```
**Done when:** every attack in the matrix is rejected by the intended rule, the fuzz oracle never finds a passing unsafe script, E01/E02/E04/E05 pass the sandbox with the expected row counts, the look-alike misread changes nothing, the data is unchanged after every run, and lint and all tests pass. Committing stays yours.

## Risks
| Risk | Handling |
|---|---|
| The parser (sqlglot) may read SQL differently from PostgreSQL | Allow-list only: exact node shapes, no unknown constructs; ASCII only; we run the *parsed* statements; server privileges (column-level UPDATE only) as a third layer |
| The role can commit an allowed update | The runner owns the transaction, never sends COMMIT, always rolls back, then verifies the data is unchanged; a test spies on `commit` |
| Connection silently pointed at another database | Identity checks plus the schema marker before any statement runs |
| A check has a hole | Adversarial matrix plus mutation fuzz with an independent oracle |
| Executed text differs from displayed text (`now()` vs `CURRENT_TIMESTAMP`) | The SHA-256 covers the displayed script; documented; the report shows what ran |
| A reviewer edits the downloaded script to COMMIT | By design outside the system; the script header says so |

---

## Build notes (what was built)

- Done as planned: category `target_table`/`touch_columns`; builder + template; static checker; sandbox runner with identity and marker checks; `prepare_script`; `scripts/show_sql.py`; DB and end-to-end tests (no Claude calls, no credits).
- **12 rules, not 11:** `select_shape` was added so the pre/post snapshots can only be plain key lookups of the updated rows.
- **Holes found by the tests and closed:** `ROLLBACK AND CHAIN` was silently read by sqlglot as a plain ROLLBACK (PostgreSQL would start a new transaction), so a token-level check now requires BEGIN and ROLLBACK to stand alone. A trailing comment after ROLLBACK parsed as an empty statement and wrongly failed a valid script; empty statements are now ignored.
- The fuzz test uses an independent judge (a simpler second opinion) and runs 1,200 mutations of a one-row and a three-row script; no unsafe script passed.
- Schema marker `COMMENT ON SCHEMA ops` added to `db/schema.sql`; re-seed once to get it.
- Test counts at the end of the phase: 696 offline, 64 database tests.
