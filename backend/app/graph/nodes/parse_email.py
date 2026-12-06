"""Read the submitted email or pasted text from the run folder."""

import json

from app.email_parser import parse_email, parse_pasted
from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.models.state import RequestState, RunStatus

NAME = "parse_email"
SOURCE_FILE = "source/email.bin"
PASTED_FILE = "source/pasted.json"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    run_dir = deps.run_dir(state.run_id)
    state.status = RunStatus.PROCESSING
    if state.source_kind == "file":
        parsed = parse_email((run_dir / SOURCE_FILE).read_bytes(), run_dir, state.source_name)
    elif state.source_kind == "pasted":
        meta = json.loads((run_dir / PASTED_FILE).read_text(encoding="utf-8"))
        images = [
            (name, (run_dir / "source" / f"image_{i:03d}.bin").read_bytes())
            for i, name in enumerate(meta["image_names"], start=1)
        ]
        parsed = parse_pasted(meta["text"], images, run_dir)
    else:
        raise ValueError("The run has no source.")
    state.email = parsed.email
    state.images = parsed.images
    state.skipped = parsed.skipped
    state.parse_warnings = parsed.warnings
    emit(
        state,
        deps,
        NAME,
        f"Read the email: {len(parsed.images)} image(s), {len(parsed.skipped)} part(s) skipped.",
    )
    return state
