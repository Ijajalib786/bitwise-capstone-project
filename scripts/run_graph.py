r"""Run a sample email through the whole graph, pause, decide, and show the result (developer tool).

    .venv\Scripts\python.exe scripts\run_graph.py E02 --decision approve
    ... --decision reject | clarify | edit      (edit changes the new status to LOST, then approves)
    ... [--no-sandbox]                          (use a stand-in instead of the sandbox database)
    ... [--live --model claude-sonnet-5-5]      (REAL Claude calls: SPENDS CREDITS)

By default Claude is replaced by a fake that answers with the golden answers in data/expected/,
so nothing is sent anywhere and no credits are spent. Output goes to data/runs/dev-graph/.
"""

import argparse
import json
import sys
from datetime import datetime, timezone

from _project import ROOT, use_project_code


def fake_client(expected: dict):
    from app.llm.fake import FakeLLM
    from app.llm.schemas import CLARIFY_TOOL, CLASSIFY_TOOL, EXTRACT_TOOL

    def entry(value):
        return {"value": value, "confidence": 0.97, "source": "image:1"}

    answers = {
        CLASSIFY_TOOL: [
            {
                "category": expected["category"],
                "confidence": 0.98,
                "explanation": "golden answer",
                "ai_directed_text": [],
            }
        ],
        CLARIFY_TOOL: [{"subject": "More information needed", "body": "Please send the details."}]
        * 2,
    }
    if expected["category"] != "unknown":
        answers[EXTRACT_TOOL] = [
            {
                "shared": {k: entry(v) for k, v in expected["shared"].items()},
                "records": [{k: entry(v) for k, v in r.items()} for r in expected["records"]],
                "ai_directed_text": [],
            }
        ]
    return FakeLLM(answers)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email", help="sample id, for example E02")
    parser.add_argument("--decision", choices=["approve", "reject", "clarify", "edit"])
    parser.add_argument("--reviewer", default="dev-reviewer")
    parser.add_argument("--no-sandbox", action="store_true")
    parser.add_argument("--live", action="store_true", help="real Claude calls: spends credits")
    parser.add_argument("--model", default=None)
    args = parser.parse_args()

    from app.categories.loader import load_categories
    from app.config import get_settings
    from app.graph.deps import GraphDeps
    from app.graph.runner import RunService
    from app.models.reports import DecisionType, ReviewDecision

    email_id = args.email.upper()
    expected_path = ROOT / "data" / "expected" / f"{email_id}.json"
    emails = list((ROOT / "data" / "emails").glob(f"{email_id}_*.eml"))
    if not expected_path.exists() or not emails:
        print(f"No sample {email_id}.")
        return 1
    expected = json.loads(expected_path.read_text(encoding="utf-8"))

    settings = get_settings()
    dev_dir = settings.runs_dir / "dev-graph"
    settings = settings.model_copy(
        update={"app_db_path": dev_dir / "app.sqlite", "runs_dir": dev_dir}
    )
    if args.live:
        from app.llm.client import AnthropicClient

        client = AnthropicClient.from_settings(settings, args.model)
        print("LIVE: this spends API credits.")
    else:
        client = fake_client(expected)

    prepare = None
    if args.no_sandbox:
        sys.path[:0] = [str(ROOT / "backend" / "tests" / "graph"), str(ROOT / "data" / "tools")]
        from conftest import offline_prepare as prepare  # the real checks, a stand-in database

    extra = {"prepare": prepare} if prepare else {}
    deps = GraphDeps(
        client=client,
        categories=load_categories(),
        settings=settings,
        runs_dir=dev_dir,
        threshold=settings.confidence_threshold,
        **extra,
    )
    run_id = f"dev-{email_id}-{datetime.now(timezone.utc):%H%M%S}"
    service = RunService(deps)
    try:
        path = emails[0]
        state = service.start_file(path.read_bytes(), path.name, run_id=run_id)
        show_events(state, 0)
        seen = len(state.events)
        print(f"\nStatus: {state.status.value}")
        if state.flags:
            print("Flags:")
            for flag in state.flags:
                print(f"  - {flag}")
        if state.sql:
            print("\n" + state.sql)
        if state.error:
            print(f"Error: {state.error}")

        if service.is_paused(run_id) and args.decision:
            steps = [args.decision]
            if args.decision == "edit":
                steps = ["edit", "approve"]
            for step in steps:
                decision = make_decision(step, args.reviewer, ReviewDecision, DecisionType)
                print(f"\nReviewer decision: {step}")
                state = service.resume(run_id, decision)
                show_events(state, seen)
                seen = len(state.events)
            print(f"\nStatus: {state.status.value}")
            if state.package_path:
                print(f"Package: {dev_dir / run_id / state.package_path}")
            if state.clarification_draft:
                print(f"Draft reply: {state.clarification_draft.subject}")
        elif service.is_paused(run_id):
            print("\nPaused for review. Pass --decision approve|reject|clarify|edit to continue.")
    finally:
        service.close()
    return 0


def make_decision(step, reviewer, ReviewDecision, DecisionType):
    if step == "approve":
        return ReviewDecision(decision=DecisionType.APPROVE, reviewer=reviewer)
    if step == "reject":
        return ReviewDecision(decision=DecisionType.REJECT, reviewer=reviewer, reason="Rejected")
    if step == "clarify":
        return ReviewDecision(
            decision=DecisionType.CLARIFY, reviewer=reviewer, note="Please confirm"
        )
    edits = [{"record": None, "field": "new_status", "value": "LOST"}]
    return ReviewDecision(decision=DecisionType.EDIT, reviewer=reviewer, edits=edits)


def show_events(state, start):
    for event in state.events[start:]:
        print(f"  [{event.level}] {event.node}: {event.message}")


if __name__ == "__main__":
    use_project_code()
    sys.exit(main())
