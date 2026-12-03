# Phase 1 Plan (first slice): Synthetic Data and Sandbox DB

## Context
Phase 0 built the foundation; the sandbox Postgres has no tables. Later phases need a mock world to parse, extract from and test SQL against. This builds the **first slice only**: the full database plus **Chargeback Status Update** (1 category, 3 emails), so it can go end to end before the other categories are added.

Your decisions: per-record fields; first slice only; you save `.msg` samples from classic desktop Outlook.

**Not in scope:** email parsing, LLM calls, SQL templates and checks, graph. No new dependencies (psycopg, PyYAML, Pillow are installed).

## Step 0: Save the plan
Write this plan to `docs/PHASE1_PLAN.md`.

## 1. Fix the data model gap (`backend/app/models/`)
Today one `FieldValue` holds a whole list of IDs with one confidence, so "1 of 3 IDs at 0.62" can't be expressed.
- `fields.py`: new `ExtractedData{shared: dict[str, FieldValue], records: list[dict[str, FieldValue]]}`; remove `list[str]` from `ParamValue`.
- `state.py`: `RequestState.fields` becomes `extraction: ExtractedData`.
- `reports.py`: `ExecutionReport.fields` becomes `extraction`. `ReviewDecision.edits` becomes a list of `FieldEdit{record: int | None, field, value}` (`None` = shared value; 0-based otherwise); duplicate targets are rejected.
- Reviewers can edit values but not add or remove records; use reject or clarify for that.
- Keep unchanged: `passed` computation, `sql_digest`, `can_approve`, decision validation. Update `tests/unit/test_models.py`.

## 2. Database (`db/`)
Schema `ops`, six tables, readable string keys, `NUMERIC(12,2)` money, `CHECK` constraints for statuses.

| Table | Key | Main columns |
|---|---|---|
| `merchants` | `merchant_id` `MRC-000000` | name, status |
| `transactions` | `transaction_id` | merchant FK, amount, currency, date |
| `chargebacks` | `case_id` `CB-000000` | transaction + merchant FK, amount, reason_code, status (`OPEN, REPRESENTMENT, WON, LOST`), status_reason, updated_at |
| `disputes` | `dispute_id` | transaction + merchant FK, dispute_amount, status, duplicate_of (self FK), closure_reason, updated_at |
| `reserves` | `reserve_id` | merchant FK, reserve_amount, status (`HELD, RELEASED`), release_date, updated_at |
| `ach_returns` | `return_id` | transaction + merchant FK, return_code, return_category, amount, updated_at |

- Composite FK `(transaction_id, merchant_id)` so a case can't point at another merchant's transaction.
- About 25 merchants, 600 transactions, 80 chargebacks, 80 disputes, 40 reserves, 60 ACH returns.
- `data/tools/generate_seed.py` writes `db/seed.sql` with a fixed random seed and fixed dates. Rows used by emails are hand-defined.
- **Look-alike IDs** (e.g. `CB-104218` / `CB-104278`) with different merchant, amount and status. A misread ID that hits a real row would still pass a row count, so this lets later phases test the guard columns.
- Obviously fake names; `.test` domains; no card, bank account or routing numbers.
- `roles.sql`: `SANDBOX_DB_USER` with no superuser/create rights; `USAGE` on `ops`; `SELECT` on the six tables; `UPDATE (status, status_reason, updated_at)` on `chargebacks` only; no INSERT/DELETE; statement and lock timeouts. Later categories add their own column grants. Safe to re-run.
- `reset.sql`: in one transaction, drop and recreate `ops`, then load schema, seed and roles. This deletes sandbox data only.

**One command:** `scripts/seed_db.py` starts `db` and runs `psql -v ON_ERROR_STOP=1 -f /sql/reset.sql` inside the container.
- `docker-compose.yml`: mount `./db:/sql:ro`; pass `SANDBOX_DB_USER`/`PASSWORD` to the container so psql reads them with `\getenv` (no password in files or command line). The container is recreated once.
- The app never gets admin credentials.

**Limit to carry into Phase 4:** database permissions can't stop the role from committing. The sandbox runner must control the transaction itself and must not execute the script's own `BEGIN`/`ROLLBACK` blindly.

## 3. Category definition (`backend/app/categories/`)
- `definition.py` (Pydantic, unknown keys forbidden) and `loader.py` (`yaml.safe_load`). Validates: approved tables are among the six; exactly one key field; enum fields list values; patterns compile.
- `definitions/chargeback_status_update.yaml`:
  - template `chargeback_status_update.sql.j2` (written in Phase 4); table `ops.chargebacks`
  - record fields: `case_id` (key, `^CB-\d{6}$`, required); guards `merchant_id`, `amount`, `current_status`
  - shared: `new_status` (required enum); `reason_code` (optional enum: `WON_ON_REPRESENTMENT, ISSUER_REVERSAL, DATA_CORRECTION`). No free text goes into SQL.
  - transitions: OPEN → REPRESENTMENT/WON/LOST; REPRESENTMENT → WON/LOST; LOST → WON
  - expected rows: `record_count` (a named rule, replacing the `len(case_ids)` expression in ARCHITECTURE, so nothing is evaluated)
- Guard rule: a record with no guard value is flagged for the reviewer.
- "Unknown" is handled in code and has no YAML.

## 4. Sample emails and expected answers (`data/`)
`data/tools/make_samples.py` draws screenshots with Pillow (its bundled default font) and builds `.eml` files with the stdlib `email` package; fixed dates, IDs and MIME boundaries so output is reproducible.

| ID | Scenario | Expected outcome |
|---|---|---|
| E01 | One chargeback, inline screenshot, clear | ready for review, 1 row |
| E02 | Spec example: grid of 3 case IDs, "won on representment", one ID blurred | ready for review, 3 rows, blurred ID flagged |
| E03 | Request matching no category | needs clarification, category `unknown` |

`data/expected/E0n.json`: category, outcome, image count, shared values, records, `must_flag` targets, expected rows (`null` if no SQL).
- Don't assert exact confidence: the model decides it, so the spec's 0.62 can't be guaranteed.
- For the blurred value, pass = correct and flagged, or empty and flagged. Wrong and unflagged is a failure.

**Your step (.msg):** after E01 exists, open it in classic desktop Outlook, save as `.msg` into `data/emails/` using a synthetic sender, and check no personal name or address was added. I then check `extract-msg` reads it with the same image count. This doesn't block the rest.

## 5. Tests and docs
- `tests/unit/test_categories.py`: valid definition loads; bad ones rejected (unknown table, no key, unknown property, unsafe YAML tag).
- `tests/unit/test_sample_data.py` (no DB): each email parses, image count matches, expected values satisfy the YAML patterns, every expected record is in the seed data with a legal transition; regenerating seed and samples reproduces the committed files.
- `tests/integration/test_sandbox_db.py`, marker `db`: row counts; expected records match; as the sandbox role, DDL, INSERT, DELETE and updates to other columns are denied; allowed update works and is rolled back. Excluded by default in `pyproject.toml`; run with `-m db`, so it never silently skips.
- Update `CLAUDE.md` (layout, commands, record convention), `docs/ARCHITECTURE.md` (models, YAML example), `README.md`. Remove `.gitkeep` from folders that get files. The Phase 0 PDF stays a snapshot (its test count will be out of date).

## Order
Step 0 → 1 (models) → 2 (database) → 3 (category) → 4 (samples) → 5 (docs, final checks). Tests are written with each step. About 1 to 1.5 days.

## Verification
```powershell
.\.venv\Scripts\python.exe scripts\seed_db.py
.\.venv\Scripts\python.exe scripts\seed_db.py   # second run must also succeed
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m pytest -m db
.\.venv\Scripts\python.exe -m ruff check backend data/tools
.\.venv\Scripts\python.exe -m ruff format --check backend data/tools
```
Also view the three screenshots: E01 readable; E02's blurred ID doubtful but recoverable by a person.

**Done when:** one command rebuilds the database, all checks above pass, and 3 emails with expected answers exist. Committing is yours.

## Remaining Phase 1 (after the slice works end to end)
Four more categories (Dispute Amount Adjustment, Reserve Release/Adjustment, ACH Return Reclassification, Duplicate Case Closure) with column grants; at least 10 emails in total covering at least 4 categories, adding conflicting values, a partly unreadable screenshot, missing information, and an email with embedded instructions (prompt injection). Phase 1's full exit criteria aren't met until then.
