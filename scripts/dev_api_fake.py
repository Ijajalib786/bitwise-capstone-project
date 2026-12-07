r"""Start the API with a FAKE Claude, for trying the UI without spending credits (developer tool).

    .venv\Scripts\python.exe scripts\dev_api_fake.py [--port 8000]

Claude is replaced by the golden answers in data/expected/, chosen by the email's subject, so the
sample emails E01-E05 (data/emails/) work from the browser. Everything else is real: the graph, the
checks and the sandbox database (every trial is rolled back). Langfuse and Teams are off. Runs and
the audit record go to data/runs/dev-fake/, not to the real ones. The second record of E02 is given
a confidence of 0.62 so the flag display can be seen.
"""

import argparse
import email
import email.policy
import sys
from concurrent.futures import ThreadPoolExecutor

from _project import ROOT, use_project_code

use_project_code()
sys.path[:0] = [str(ROOT / "backend" / "tests"), str(ROOT / "data" / "tools")]

import uvicorn  # noqa: E402
from support import CLARIFY_ANSWER, classification_answer, extraction_answer, golden  # noqa: E402

from app.api.service import ApiService  # noqa: E402
from app.audit.store import AuditStore  # noqa: E402
from app.categories.loader import load_categories  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.graph.deps import GraphDeps  # noqa: E402
from app.graph.runner import RunService  # noqa: E402
from app.llm.client import ToolResult  # noqa: E402
from app.llm.schemas import CLARIFY_TOOL, CLASSIFY_TOOL, EXTRACT_TOOL  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.llm import CallRecord  # noqa: E402
from app.notify.teams import Notifier  # noqa: E402
from app.observability.langfuse_utils import Tracer  # noqa: E402


def load_subjects() -> dict[str, str]:
    subjects = {}
    for path in sorted((ROOT / "data" / "emails").glob("E0*.eml")):
        message = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        subjects[path.name[:3]] = str(message["subject"] or "").strip()
    return subjects


class SampleLLM:
    """Answers with the golden answer of whichever sample email it is shown."""

    model = "fake-golden"

    def __init__(self) -> None:
        self.subjects = load_subjects()

    def _sample(self, content: list[dict]) -> str:
        text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
        for email_id, subject in self.subjects.items():
            if subject and subject in text:
                return email_id
        return "E03"  # nothing recognised: behave like an unclear request

    def call_tool(self, *, purpose, system, content, tool) -> ToolResult:
        email_id = self._sample(content)
        expected = golden(email_id)
        if tool["name"] == CLASSIFY_TOOL:
            data = classification_answer(expected["category"])
        elif tool["name"] == EXTRACT_TOOL:
            data = extraction_answer(email_id)
            if email_id == "E02" and len(data["records"]) > 1:
                for field in data["records"][1].values():
                    field["confidence"] = 0.62
        elif tool["name"] == CLARIFY_TOOL:
            data = CLARIFY_ANSWER
        else:
            raise AssertionError(f"unexpected tool {tool['name']}")
        return ToolResult(
            data=data,
            record=CallRecord(purpose=purpose, model=self.model, input_tokens=10, output_tokens=5),
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="API with a fake Claude (no credits).")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    base = get_settings()
    folder = ROOT / "data" / "runs" / "dev-fake"
    folder.mkdir(parents=True, exist_ok=True)
    settings = base.model_copy(
        update={"app_db_path": folder / "app.sqlite", "runs_dir": folder / "runs"}
    )
    store = AuditStore(settings.app_db_path)
    store.mark_interrupted()
    deps = GraphDeps(
        client=SampleLLM(),
        categories=load_categories(),
        settings=settings,
        runs_dir=settings.runs_dir,
        threshold=settings.confidence_threshold,
        listener=lambda run_id, event: store.add_event(run_id, event),
    )
    service = ApiService(
        runs=RunService(deps),
        store=store,
        notifier=Notifier(),
        tracer=Tracer(),
        settings=settings,
        executor=ThreadPoolExecutor(max_workers=4, thread_name_prefix="run"),
        llm_ready=lambda: True,
    )
    print("FAKE Claude: no credits are spent and nothing is sent to Langfuse or Teams.")
    uvicorn.run(create_app(service), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
