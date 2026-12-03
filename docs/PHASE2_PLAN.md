# Phase 2: Email Intake and Parsing

**Goal:** turn a `.eml` file, a `.msg` file, or pasted text plus uploaded images into clean text, headers and a list of **verified** images, ready for the LLM in Phase 3.

**Why it matters:** an email is untrusted input from outside the system. Its images, filenames, headers and text can be broken or hostile. This phase is where that is made safe, before anything reaches the model or the disk.

**Not in scope:** calling Claude, classification, extraction, SQL, the graph nodes (Phase 5) and upload endpoints (Phase 6). No new packages: stdlib `email`, `extract-msg` and Pillow are already installed.

## Current state (29 Nov 2026)
- Three `.eml` samples exist (E01 inline image, E02 inline image with one blurred ID, E03 attached image).
- `.msg` samples now exist for E01–E03 (saved from Outlook, then sanitized with `data/tools/sanitize_msg.py`; see `data/emails/README.md`). What they showed: HTML-only body, `Re:`/`Fw:` subjects, a trailing NUL on text properties, and the image referenced by `cid:`. The `.msg` reader must handle all four.
- `EmailContent` and `ImageRef` exist in `backend/app/models/state.py` but are minimal.

## Decisions (recommended choices applied; tell me to change any)
| # | Decision | Choice and reason |
|---|---|---|
| D1 | Image format downstream | **Everything is saved as PNG.** Allowed inputs are PNG and JPEG only (the spec's formats). JPEGs are decoded and saved losslessly, which strips camera/GPS metadata. Transparent images are flattened onto white, so nothing can hide in transparency. |
| D2 | Resizing for the model | **Not in this phase.** Originals are kept at full size for the reviewer's screen; the smaller copy for Claude is made in Phase 3, where the model's limits are known. Shrinking small screenshot text would make blurry IDs worse. |
| D3 | HTML-only emails | **Visible text only.** Scripts, styles and hidden elements (`display:none`, `visibility:hidden`, zero font size, `hidden` attribute) are dropped. Best effort, not a guarantee. |
| D4 | Forwarded emails (attached `message/rfc822`) | **Read, to a depth of 2.** Text is added under a "Forwarded message" label; images are included. |
| D5 | Hidden "instructions" in email text | **The parser does not judge them.** It passes text through as data. Defence is in Phase 3 (prompts) and in the design: values must match each category's strict patterns and still pass the SQL checks and human review. |

## Tasks

### 2.1 Models (`backend/app/models/state.py`)
- `ImageRef` gains: `sha256`, `width`, `height`, `size_bytes`, `source` (`inline` or `attachment`), `display_name` (cleaned, for the UI only). Its `path` is always generated, never taken from the email.
- New `SkippedPart{kind, name, reason}`: everything not used, with a reason the reviewer can read.
- New `ParsedEmail{email, images, skipped, warnings}`. This is what Phase 3 receives.
- `EmailContent` gains `message_id` and `format` (`eml`, `msg`, `pasted`).
- New `EmailParseError`: raised only when nothing usable exists. The message is safe to show to a user.

### 2.2 Limits (`email_parser/limits.py`)
| Limit | Value |
|---|---|
| Email size | 25 MB |
| Images kept | 10 (extra ones are listed as skipped, not silently dropped) |
| Size per image | 10 MB |
| Pixels per image | 40 million (checked from the header **before** decoding, to stop decompression bombs) |
| Text length | 100,000 characters (cut with a warning) |
| Forwarded-message depth | 2 |

### 2.3 Text and headers (`email_parser/text.py`)
- Prefer the plain-text part; fall back to HTML converted with stdlib `html.parser` (D3).
- Remove control characters, zero-width characters and bidirectional-override characters, which can hide text from a human reviewer. Keep normal newlines and tabs.
- Decode encoded headers (RFC 2047) and non-English text correctly. Cap header lengths.
- Keep `Date` as the raw header text; do not guess time zones.

### 2.4 Images (`email_parser/images.py`)
For every image candidate, in this order:
1. Check size, then **identify the real format from the bytes with Pillow**. The declared content type and file extension are ignored.
2. Reject anything that is not PNG or JPEG (GIF, SVG, executables renamed `.png`, and so on). Check pixel count from the header.
3. Decode, flatten transparency, save as PNG to `data/runs/<run_id>/images/001.png`, `002.png`, ... The name comes from a counter, **never from the email**, so a name like `../../x.png` cannot write elsewhere.
4. Drop exact duplicates (same SHA-256), for example an image that is both inline and attached.
5. Number in message order. These numbers are the `image:N` references used later in `source`.

### 2.4b Readers (`email_parser/`)
- `eml.py`: walk the message tree with the stdlib `email` package (`policy.default`); map `cid:` references to inline parts; collect images, text and forwarded messages; record non-image attachments as skipped.
- `msg.py`: the same, using `extract-msg`, with the body taken from plain text, then HTML, then converted RTF. Sender fallback when only an internal Exchange address is present.
- `pasted.py`: text plus a list of uploaded `(filename, bytes)` images; no headers.
- `parse.py`: one entry point, `parse_email(source, run_dir)`. It identifies `.msg` by its file signature, not just the extension.
- Malformed input is parsed as far as possible, with warnings. `EmailParseError` only if nothing usable remains.

### 2.5 Developer tool
`python -m app.email_parser <file>` prints a summary (headers, text, images found, skipped parts, warnings) and writes images to a folder you choose. Used for checking samples by eye, and in your test steps below.

### 2.6 The `.msg` samples (done)
The three `.msg` samples exist and are sanitized, so the `.msg` reader can be proven against real Outlook files. Strip trailing NULs from subjects, sender names and content IDs, and use the HTML body when the plain-text body is empty.

## Tests
Hostile cases are built inside the tests (nothing dangerous is committed as a file).

| Area | Cases |
|---|---|
| Samples | E01–E03: subject, sender, body, image count, inline vs attachment, and **pixel-identical** images compared with what `make_samples.py` draws |
| Image safety | Fake PNG (text bytes); GIF; huge-dimension bomb; oversize file; 11 images; duplicates; transparent image flattened; JPEG with GPS metadata comes out clean; image named `../../evil.png` stays inside the run folder |
| Text | HTML with a hidden block and a script; zero-width and bidi characters; encoded non-ASCII headers; very long body |
| Structure | Forwarded email with an image; `cid:` pointing to a missing part; no text at all; no images at all; email over 25 MB; empty bytes; random bytes; truncated file |
| Robustness | Deterministic mutation loop over E02 (truncate and flip bytes at many positions): must never crash with anything except `EmailParseError`, and never write outside the run folder |
| Pasted | Text plus uploaded images share the same image checks |
| `.msg` | Parsed `.msg` matches the `.eml` of the same message (tests exist for every `.msg` found in `data/emails/`, and none are skipped silently) |

## Docs
Update `docs/ARCHITECTURE.md` (parser layout and models), `CLAUDE.md` (email content is untrusted; images are named by counter; parser commands) and `README.md` (status, the developer tool).

## Order
2.1 models → 2.2 limits → 2.3 text → 2.4 images → eml reader and sample tests → pasted → hostile tests and mutation loop → developer tool → `.msg` reader (final check when your sample exists) → docs. About one day.

## Build notes (result)
Built as planned, with these differences:
- `ImageRef` has no separate `source` field: the existing `inline` flag already says inline versus attached. `path` is relative to the run folder (`images/001.png`), so checkpoints stay portable. `display_name`, `sha256`, `width`, `height` and `size_bytes` were added.
- The `.msg` reader treats an image as inline when the message HTML links to it with `cid:`. Outlook also moves a forwarded attachment into the body, so `E03.msg` reports its image as inline while `E03.eml` reports it as attached. Both are correct for their own file.
- RTF-only `.msg` bodies are not supported yet. They produce a warning. No real sample exists to test against.
- Forwarded messages: Python reports them as a "multipart" part, so the check for them must come first. A test found this.
- Python's HTML parser follows the HTML standard, so an unclosed `<title>` swallows the rest of the page, as in a browser. An unclosed `<head>` is handled.
- Dedupe compares the normalized PNG, so the same picture saved two ways counts once.
- Mutation testing: 600 damaged `.eml` and `.msg` inputs in a one-off run, 120 in the test. Every one parsed or was refused cleanly.

## Verification
```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check backend data/tools
.\.venv\Scripts\python.exe -m ruff format --check backend data/tools
.\.venv\Scripts\python.exe -m app.email_parser data\emails\E02_three_cases_blurred.eml
```
(The last command needs `backend` on the path; the plan's final step settles the exact form.)

**Done when:** every sample parses to the correct text and image count, the hostile and mutation tests pass, and the `.msg` sample parses the same as its `.eml` twin.

## Sequencing
Phase 1's remaining work (four more categories, at least seven more emails) is deliberately **not** done before this. We build the chargeback slice through Phases 2 to 5 first, then widen. After Phase 2 the natural next step is Phase 3 (Claude reads E01–E03), where your Anthropic key is first used.
