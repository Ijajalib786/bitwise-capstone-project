# Phase 5 Plan: the LangGraph workflow with a human review pause (chargeback slice)

## Context
Phases 3 and 4 produced the pieces: parse an email, classify, extract and validate values (`app.llm`), then build, check and sandbox-try a script (`app.sql.verify.prepare_script`). Nothing yet chains them, pauses for a human, or produces the final package. Phase 5 wires them into one LangGraph graph: **email in -> pause at review -> resume with a decision -> package (approve) / regenerate (edit) / end (reject, clarify)**. Exit criterion from the roadmap: a script runs email -> pause -> resume(approve) -> package, and the reject and clarify paths also work.

**Not in scope:** REST API, SSE endpoint, Langfuse, Teams (Phase 6); UI (Phase 7); other categories' templates. No new packages (`langgraph 1.2.24`, `langgraph-checkpoint-sqlite 3.1.3` are installed). No live Claude calls: all tests use `FakeLLM`, so **no credits are spent**.

## Rules this phase must keep
Human review is mandatory (only an `approve` decision produces a package); approval is refused server-side unless `RequestState.can_approve` is true for exactly the current SQL; Claude never writes SQL; flags are set by code; every step is an event; one node per file in `backend/app/graph/nodes/`.

## Design

### State and events
Reuse `RequestState` (`app/models/state.py`): it already holds email, images, classification, extraction, flags, sql, both reports, review, clarification draft, events, llm calls and `can_approve`. Add only what is missing: `category` problems (`build_problems: list[str]`), `package_path`, and `error`. Nodes return **updates**; a small `emit()` helper appends a `RunEvent` and calls an optional listener (Phase 6 plugs SSE and the audit record into it).

Risk to settle first (a small spike test before the rest): how LangGraph's checkpointer serializes a Pydantic state across a restart. If it cannot round-trip `RequestState` cleanly, the graph stores the state as one JSON-safe dict (`model_dump(mode="json")`) and nodes rebuild the model. Either way a test must prove a paused run resumes from a **new process-like graph instance** reading the same SQLite file.

### Nodes (`backend/app/graph/nodes/`, one per file)
| Node | Does | Reuses |
|---|---|---|
| `parse_email` | bytes or pasted text -> `ParsedEmail` | `app.email_parser.parse_email / parse_pasted` |
| `extract_images` | confirm images are on disk and load the model blocks | `app.llm.images.load_model_images` |
| `classify` | category + confidence; low confidence adds a flag | `app.llm.classify.classify` |
| `extract_fields` | values per record | `app.llm.extract.extract` |
| `validate_fields` | recompute flags from the current values (also used after edits) | `app.llm.validation.validate_extraction` |
| `build_sql` | build, static checks and sandbox, in one call | `app.sql.verify.prepare_script` |
| `static_checks`, `sandbox_test` | report-only nodes that emit the per-step events from the single `ScriptResult`, so the graph shows each step without running anything twice | `ScriptResult` |
| `human_review` | `interrupt()` with a review payload; on resume validates the decision | `ReviewDecision` |
| `draft_clarification` | reply draft for unknown category / no rows / reviewer request | `app.llm.clarify.draft_clarification` |
| `finalize` | writes the package, sets `APPROVED` | `ExecutionReport`, `sql_digest` |

`run_ai_steps` stays as the standalone evaluation helper; the nodes call the same lower-level functions and the same injection-warning helper, and a test with `FakeLLM` asserts the graph and `run_ai_steps` give identical classification, extraction and flags (no divergence).

### Routing (`graph/routing.py`)
- after `classify`: Unknown -> `draft_clarification` -> END (status `clarification_sent`); else `extract_fields`.
- after `extract_fields`/`validate_fields`: no rows -> `draft_clarification` -> END; otherwise `build_sql`.
- build failure or failed checks or failed sandbox: still go to `human_review` **with flags**, but `can_approve` stays false.
- after `human_review`:
  - `approve` -> `finalize` only if `can_approve`; otherwise the refusal is recorded as an event and the graph **pauses again** (a failing script can never be approved).
  - `edit` -> apply edits (below) -> `validate_fields` -> `build_sql` -> back to review (new SQL, new hashes, new reports).
  - `reject` -> record reason -> END (`rejected`).
  - `clarify` -> `draft_clarification` using the reviewer's note -> END (`clarification_sent`).

### Edits
`FieldEdit` (record index or shared, field, value). Applying one sets the value with `confidence 1.0`, `source "reviewer"`, then the normal `validate_fields` re-checks format, transitions and duplicates, and the script is rebuilt from scratch. Edits can change values only: no records added or removed (already enforced by `ReviewDecision`). Edit counts are capped to stop endless loops (e.g. 10 per run).

### Persistence, resume and errors
- SQLite checkpointer at `settings.app_db_path` (`data/app.sqlite`, gitignored), thread id = run id. A run folder `data/runs/<run_id>/` holds images and the package.
- A small `run_service` (`graph/runner.py`): `start_run(...)` returns at the pause; `resume(run_id, decision)`; `get_state(run_id)`. This is what Phase 6's API and the dev CLI both call.
- Node errors: transient LLM errors already retry inside `app.llm`; any other exception is caught in a wrapper, recorded as an error event, sets status `FAILED` and ends cleanly. Messages never contain keys or script text.
- Review payload (what the reviewer sees at the pause): fields with confidence and flags, flags (injection warnings first), SQL, both reports, whether approval is allowed and why not.

### Finalize and package
Only after an approved decision with `can_approve`: build `ExecutionReport` (its validator re-checks decision, hashes and passes), write `data/runs/<run_id>/package/<run_id>.sql` and `report.json`. The `.sql` is exactly the checked script (ends with ROLLBACK; COMMIT stays a manual edit by the reviewer).

### Developer tool
`scripts/run_graph.py E01 --decision approve|reject|clarify|edit` uses the `FakeLLM` loaded with the golden answer (no credits, offline) and prints the events, the pause, the decision and the package path. An opt-in `--live` flag (spends credits, needs the user's go-ahead) uses the real client.

## Tests (no network, no credits)
- **Graph (`backend/tests/graph/`, FakeLLM + the real sandbox where `-m db` is needed):** happy path email -> pause -> approve -> package exists and its report validates; reject; clarify; unknown category -> clarification draft; no rows -> clarification; edit loop (change a value, new SQL and hashes, flags recomputed); a bad edit value is flagged and the build refuses it; **approval refused when the checks failed**, and when the SQL changed after the checks; edit cap; injection email gives warnings first in flags and the same safe script.
- **Persistence:** pause, drop the graph object, build a new one on the same SQLite file, resume and finish; a rejected or finished run cannot be resumed twice.
- **Equivalence:** graph vs `run_ai_steps` give the same classification, extraction and flags on E01-E05.
- **Events:** every node emits an event; error path sets `FAILED` without leaking text.
- Offline tests must not need Docker: the `sandbox_test` step is injectable so graph tests run with a stub and a smaller `-m db` set runs against the real database.

## Files
New: `backend/app/graph/{builder.py,routing.py,events.py,runner.py}`, `backend/app/graph/nodes/*.py` (11 files), `backend/app/audit/package.py`, `scripts/run_graph.py`, tests in `backend/tests/graph/`.
Changed: `backend/app/models/state.py` (few fields), `docs/ARCHITECTURE.md`, `CLAUDE.md`, `README.md`, `docs/PHASE5_PLAN.md` (copy of this plan plus build notes).
Reused: everything in the table above, `FakeLLM` (`app/llm/fake.py`), `AnthropicClient`, `get_settings`, `load_categories`, golden answers in `data/expected/`.

## Order
1 spike: checkpointer round-trip of the state; 2 events + state fields; 3 nodes and routing; 4 builder, runner and persistence; 5 package + finalize; 6 graph tests (offline, then `-m db`); 7 `run_graph.py` and docs; 8 final verification. About two to three days.

## Verification
```powershell
.\.venv\Scripts\python.exe -m pytest                 # offline, incl. graph tests
.\.venv\Scripts\python.exe -m pytest -m db           # graph against the real sandbox
.\.venv\Scripts\python.exe -m ruff check backend data/tools scripts
.\.venv\Scripts\python.exe scripts\run_graph.py E02 --decision approve   # offline demo, package written
.\.venv\Scripts\python.exe scripts\run_graph.py E02 --decision reject
.\.venv\Scripts\python.exe scripts\run_graph.py E03 --decision clarify
```
**Done when:** approve, edit, reject and clarify paths all work offline; a paused run survives a restart; approval is impossible when checks failed; the package validates as an `ExecutionReport`; lint and all tests pass. Committing stays yours.

## Risks
| Risk | Handling |
|---|---|
| Checkpointer cannot round-trip the Pydantic state | Spike first; fall back to a JSON dict state |
| Graph and `run_ai_steps` drift apart | Shared helpers plus an equivalence test |
| Approval bypass through resume payloads | Decision validated by `ReviewDecision`; approve re-checks `can_approve` inside the graph; Phase 6 repeats the check in the API |
| Endless edit loop or double resume | Edit cap; terminal statuses reject further resumes |
| Secrets or script text in errors/events | Errors reduced to type and short safe message; tests assert it |

---

## Build notes (what was built)

- Built as planned: `graph/{builder,routing,events,flags,deps,parsed,runner}.py`, 13 node files in `graph/nodes/`, `audit/package.py`, `scripts/run_graph.py`, tests in `tests/graph/` (offline) and `tests/integration/test_graph_sandbox.py` (`-m db`). No Claude calls, no credits.
- **Spike result:** LangGraph can save a Pydantic state, but warns that unregistered types will be blocked in a future version. The graph therefore stores the run as one plain JSON dict (`{"run": ...}`) and each node rebuilds `RequestState`; nothing in the checkpoint needs our classes to be read back.
- **Deviations:** (1) `prepare_review` is a separate node before `human_review`, so the `awaiting_review` status is saved before the pause. (2) On the first pass the checks on extracted values run inside `extract()`, so `validate_fields` is used only after an edit. (3) `static_checks` and `sandbox_test` only report: both ran inside `build_sql` through `prepare_script`.
- **Bug found by the tests:** `ExecutionReport.sql` stripped whitespace, which changed the SHA-256 the reports vouch for and made every approval fail. It is now kept exactly as checked.
- **Edit handling:** an edited value gets source `reviewer` and confidence 1.0; the checks see it as `text` and the source is restored afterwards. `_flag` no longer repeats a reason already in a note. Known limit: a field flagged earlier stays marked flagged (cosmetic, never gating) until the run is re-extracted.
- **Refusals** (approve with failed checks or stale reports, bad or unknown edit targets, edit cap of 10, invalid decisions) leave the run waiting and are recorded as events.
- Test counts at the end: 737 offline, 69 database tests.
