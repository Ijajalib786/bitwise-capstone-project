# Phase 7 Plan: Reviewer UI (React + Vite + Tailwind v3)

## Context
Phase 6 delivered every endpoint a reviewer needs, but only through Swagger. Phase 7 builds the browser UI so **one reviewer can handle an entire request from the browser alone** (exit criterion): submit an email, watch progress, review values/SQL/checks, decide, and download the package; plus a template library and a history/audit view.

The frontend is only a scaffold (`App.tsx` health badge, `api/client.ts`, Tailwind configured, Vite proxies `/api` to 127.0.0.1:8000, CORS already allows :5173). React 19, TypeScript, Vite 8, Tailwind 3.4. **No new packages** (your choices: built-in hash router, no UI test framework, clean light theme with dense tables).

**Not in scope:** login, dark mode, other categories, Docker packaging (Phase 8), changing the SQL safety model. The UI never builds or edits SQL and never decides approvability: it only displays what the server says (`can_approve`, `blocked_reason`) and the server re-checks every decision.

## What the API already gives us (no backend change needed for the core)
`GET /api/requests/{id}` returns: status, `email` (subject/body/sender text), `images[]` (index, size, name), `skipped`, `parse_warnings`, `classification`, `extraction` ({shared, records[] of {value, confidence, source, flagged, note}}), `flags`, `sql`, `build_problems`, `static_report`, `sandbox_report`, `can_approve`, `blocked_reason`, `edits_left`, `waiting_for_decision`, `clarification_draft`, `package_ready`, `error`, `decisions`. Plus list, events (SSE), images, review, package, templates, config.

One small gap: there is no "SQL before the edit" for the before/after view. Plan: the UI remembers the previous SQL **in the browser session** (the last SQL it saw for that run) and diffs against it after an edit. No backend or storage change (the audit store deliberately holds no SQL).

## Design

### Structure (`frontend/src/`)
- `api/` : `client.ts` (typed `fetch` wrapper with one error type; reads the server's short `detail` message), `types.ts` (TypeScript mirrors of the payloads above), `events.ts` (EventSource wrapper using `Last-Event-ID`/`?after=` to resume, closes on a terminal status).
- `router.ts` : tiny hash router (`#/`, `#/new`, `#/requests`, `#/requests/:id`, `#/templates`). ~40 lines, no dependency.
- `hooks/` : `useRequest(id)` (fetch detail, refetch on each SSE event and after a decision), `useEvents(id)`, `useReviewerName()` (typed name kept in `localStorage`; sent as `reviewer`).
- `pages/` : `IntakePage`, `RunPage` (progress + review in one screen, by status), `HistoryPage`, `TemplatesPage`.
- `components/` : `AppShell` (nav, backend status), `StatusBadge`, `FlagList`, `EventLog`, `EmailPanel`, `ImageViewer`, `FieldTable`, `SqlViewer`, `SqlDiff`, `CheckResults`, `DecisionBar`, `ClarificationPanel`, `PackageLinks`, `ConfigPanel`.

### Screens
1. **Intake (`#/new`)**: tabs "Upload file" / "Paste text + images". File: .eml/.msg picker with the server's size limit shown (from `/api/config`); paste: textarea plus image picker (cap from config); optional category dropdown (from `/api/templates`). Sends only filled fields (avoids the Swagger placeholder problem). On 202 go to `#/requests/{id}`. Clear messages for 413/422/503 (e.g. "ANTHROPIC_API_KEY is not set").
2. **Run page (`#/requests/:id`)**, layout depends on status:
   - *queued/processing*: live **EventLog** (SSE) with step names and levels; auto-moves to review when status becomes `awaiting_review`.
   - *awaiting_review*: two-column review screen.
     - Left: **EmailPanel** (subject, sender, body as plain text, never as HTML) and **ImageViewer** (thumbnails from `/images/{n}`, click to enlarge; field sources `image:N` are links that open image N).
     - Right: **FlagList** (injection warnings first and visually distinct), **FieldTable** (shared values, then one row per record; confidence bar, amber for flagged/low confidence, note shown, source link; editable cells with a pending-edits counter and "edits left" from the server), **SqlViewer** (monospace, read-only, copy button, banner that it ends in ROLLBACK), **SqlDiff** (after an edit: previous vs new SQL, line diff computed in the browser), **CheckResults** (each static rule pass/fail with reason; sandbox expected vs actual rows and error).
     - Sticky **DecisionBar**: reviewer name field (required), **Approve** (disabled with the server's `blocked_reason` as tooltip/message when `can_approve` is false; still sends nothing the server would not re-check), **Apply edits** (regenerates), **Reject** (modal asks for reason), **Request clarification** (modal asks for note). A 409 shows the server message and refreshes the run.
   - *clarification_drafted*: **ClarificationPanel** shows the drafted email (subject/body) with a copy button and the explicit note that nothing is sent.
   - *approved*: **PackageLinks** (zip, .sql, report) and a read-only summary with the decision history.
   - *rejected / failed*: reason/error and the decision history.
3. **History (`#/requests`)**: table (run id, status badge, category, source name, rows, flags, reviewer, updated) with status filter and paging (`limit`/`offset`), row click opens the run; approved rows link to the package.
4. **Templates (`#/templates`)**: categories with description, target table, approved tables, shared/record fields (role, type, required, guard/key markers), row-count rule, template present.
5. **Settings strip** (on the Templates page or a header menu): confidence threshold slider (0-1, applies to new runs), Teams on/off (shown only if configured), read-only limits, model, folders; Langfuse "on/off" indicator. Webhook address is never shown (server never returns it).

### Safety and UX rules for the UI
- Render everything from emails/Claude as **text** (React escaping; no `dangerouslySetInnerHTML`, no markdown/HTML rendering). SQL is shown but never executed or editable.
- Approve is never enabled client-side beyond what the server's `can_approve` says; the UI repeats nothing of the safety logic.
- Double-submit protection (disable buttons while a request is in flight); busy 409 handled.
- Accessible: labels on inputs, keyboard-reachable buttons, status text not color-only (amber/red also carry icons/words).
- Errors always shown in a visible banner with the server's short message; network failure shows "API unreachable" with retry.
- Dense, clean light style: slate neutrals, blue primary, amber warnings, red blocks, green passes; `tabular-nums` for numbers; tables use sticky headers.

### Backend touch-ups (small, only if testing shows a need)
- `GET /api/requests/{id}` and list already suffice. If the SSE `EventSource` cannot send headers, `?after=` is already supported (used instead of `Last-Event-ID`).
- Optional: serve the built UI from FastAPI (`frontend/dist`) is deferred to Phase 8 (Docker); in dev the Vite proxy is used.

## Files
New: `frontend/src/{router.ts, api/types.ts, api/events.ts, hooks/*, pages/{IntakePage,RunPage,HistoryPage,TemplatesPage}.tsx, components/*}`.
Changed: `frontend/src/App.tsx` (shell + router), `frontend/src/api/client.ts` (typed calls), `frontend/src/index.css` (small base styles), `README.md` and `CLAUDE.md` (UI commands/conventions), `docs/ARCHITECTURE.md` (UI section), new `docs/PHASE7_PLAN.md` (copy of this plan plus build notes).
Reused: existing Vite proxy/CORS, Tailwind setup, `fetchHealth`, all Phase 6 endpoints.

## Build order (vertical slices; each verified in the browser)
1. Foundation: types, client, router, shell, status badge, reviewer-name hook.
2. Intake page + submit; run page skeleton with live EventLog (SSE).
3. Review screen read-only: email, images, flags, field table, SQL viewer, check results.
4. Decisions: approve, reject, clarify modals, edit cells + regenerate, SqlDiff, 409/refusal handling.
5. Clarification and approved views, package downloads.
6. History and Templates pages; settings strip.
7. Polish (empty/error/loading states, keyboard and responsive checks), docs, final verification.

## Verification
```powershell
npm.cmd --prefix frontend run build     # type-check + production build must pass
.\.venv\Scripts\python.exe -m pytest    # backend still green (no backend change expected)
```
Manual end-to-end in the built-in browser (dev servers: API on 8000, Vite on 5173):
- **Free path (no credits):** start the API with a fake-Claude launcher is not available, so UI states are first checked against seeded audit rows and the `/api/config`, `/api/templates`, history and 404 paths, plus the type-checked components with the stored fixture JSON.
- **Live path (spends a few cents, sends a Langfuse trace; only with your go-ahead):** submit E02 from the browser, watch the live log, see flags and the 3 rows (one at 0.62), edit a value, see the SQL diff, approve, download the package, then check Langfuse. Repeat with E05 (injection warning shown first), E03 (clarification draft), and the `MRC-000099` edit (Approve disabled/409).
- Check responsive layout, keyboard use, and that no email/Claude text is rendered as HTML.

**Done when:** a reviewer completes submit, review, edit, decide and download entirely from the browser; the type-check/build passes; backend tests still pass; docs updated. Committing stays yours.

## Risks
| Risk | Handling |
|---|---|
| UI states hard to exercise without spending credits | Dev-only fixtures of real API responses (from fake-Claude backend runs) used for manual checks; live pass only with your go-ahead |
| SSE reconnects, duplicate events | Track last `seq`, resume with `?after=`, de-duplicate by seq, close on terminal status |
| XSS from email text | Render as text only; no HTML injection APIs; images only via the verified PNG endpoint |
| Client trusting its own state for approval | Button state comes only from the server's `can_approve`; server returns 409 regardless |
| No automated UI tests (your choice) | Strict TypeScript, build in verification, manual checklist in `docs/PHASE7_PLAN.md`; adding Vitest later remains possible |
| Effort (about 5 days) | Slices ordered so intake + review + approve works first; history/templates/settings last |

## Build notes (what changed from the plan)
- No backend change was needed. The terminal status for a clarification is `clarification_sent` (shown as "Clarification drafted").
- The step log uses `fetch` streaming instead of `EventSource`: `EventSource` reconnects forever after the server closes a finished stream. The hook replays stored events, follows live only while the run is active, resumes with `?after=<seq>` and de-duplicates by `seq`.
- Added a developer tool, `scripts/dev_api_fake.py`, plus `frontend/vite.fake.config.ts` and the `api-fake` / `web-fake` launch entries: the API on port 8001 with a FAKE Claude (golden answers for E01-E05; E02's second row is set to 0.62) and the UI on port 5174. No credits, no Langfuse or Teams. Runs go to `data/runs/dev-fake/`.
- Manual browser checklist, all passed on the fake backend: intake (paste), review layout, 0.62 flag highlight, edit + SQL diff, failed sandbox trial blocks Approve with the server's reason, approve + package links, reject with reason, clarification draft, injection warnings in red first, history, templates and settings, mobile width. Not yet done: a pass with real Claude (spends credits).
