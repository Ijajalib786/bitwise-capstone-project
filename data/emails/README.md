# Sample emails

All synthetic. Never commit a file that contains a real name, address or account detail.

| Files | How they are made |
|---|---|
| `E0n_*.eml` | **Generated** by `python data/tools/make_samples.py`. Do not edit by hand, and do **not** replace them with Outlook exports: the tests compare them with the generator, and Outlook adds real account headers. |
| `E0n_*.msg` | Saved from classic desktop Outlook (open the `.eml`, then Save As), then **sanitized** with `python data/tools/sanitize_msg.py data/emails/<file>.msg`. |

## Adding a `.msg` sample
1. Save the `.msg` next to its `.eml` with the same name.
2. Run the sanitizer on it. It replaces your name, address, tenant IDs and server names with synthetic text of the same length.
3. Run `python data/tools/sanitize_msg.py --check data/emails/*.msg`, then `python -m pytest`. The tests fail if a `.msg` still holds a non-synthetic address or an Outlook server name.

The check cannot prove a file is clean, so look at any new sample before committing it.

## Quirks of Outlook `.msg` files (the parser must handle these)
- The body is **HTML only**; the plain-text body is empty.
- Subjects start with `Re:` or `Fw:`, and text properties end with a NUL character.
- The image is an ordinary attachment referenced by `cid:` from the HTML.
- Outlook may re-save the PNG with different bytes. The pixels stay the same, so compare pixels, not hashes.

A copy of the original Outlook files, which contain real details, is kept in `data/local_backup/`. Git ignores that folder. Never share it.
