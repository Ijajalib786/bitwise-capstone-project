"""Evaluate the AI steps on the sample emails.

    .venv\\Scripts\\python.exe scripts\\eval_llm.py --dry-run   (no network: shows what is sent)
    .venv\\Scripts\\python.exe scripts\\eval_llm.py --live --model claude-sonnet-5-5 --repeat 3

--live calls Claude and SPENDS CREDITS. Nothing else in this project does. Each run prints
token totals; pass --price-in and --price-out (US dollars per million tokens) to also see a
cost estimate. Prices are never built in because they change.
"""

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone

from app.categories.loader import load_categories
from app.config import REPO_ROOT, get_settings
from app.email_parser import EmailParseError, parse_email
from app.llm.client import AnthropicClient
from app.llm.errors import LLMError, LLMRequestRejected
from app.llm.images import load_model_images
from app.llm.messages import build_content, classify_instruction, extract_instruction, load_prompt
from app.llm.pipeline import run_ai_steps
from app.llm.schemas import classification_tool, extraction_tool
from app.llm.scoring import EmailScore, score_email, summarise
from app.models.llm import CallRecord

EXPECTED_DIR = REPO_ROOT / "data" / "expected"
EMAILS_DIR = REPO_ROOT / "data" / "emails"


def load_expected(only: list[str]) -> list[dict]:
    items = [
        json.loads(p.read_text(encoding="utf-8")) for p in sorted(EXPECTED_DIR.glob("E*.json"))
    ]
    return [e for e in items if not only or e["id"] in only]


def _estimate_tokens(content: list[dict], system: str, parsed, tool: dict) -> int:
    """Rough input tokens for one call.

    Fitted to two real calls (1,457 and 3,320 tokens; the estimate lands within about 3% of
    both): text at 3 characters per token, the tool definition at 2.5, width x height / 750
    for each image, and about 300 tokens of fixed overhead for tool use. Other emails will be
    close, not exact. The live report lists the real counts.
    """
    text = len(system) + sum(len(b.get("text", "")) for b in content)
    images = sum(ref.width * ref.height // 750 for ref in parsed.images)
    return round(text / 3 + len(json.dumps(tool)) / 2.5 + images + 300)


def dry_run(items: list[dict], repeat: int) -> int:
    settings, categories = get_settings(), load_categories()
    system = load_prompt("system")
    print("=== System prompt (sent with every call) ===")
    print(system)
    calls = 0
    total_tokens = 0
    for expected in items:
        run_dir = settings.runs_dir / "eval-dry-run" / expected["id"]
        parsed = parse_email(
            (EMAILS_DIR / expected["email"]).read_bytes(), run_dir, expected["email"]
        )
        blocks = load_model_images(run_dir, parsed.images)
        classify_content = build_content(parsed, blocks, classify_instruction(categories))
        steps = [("classify", classify_content, classification_tool(categories))]
        if expected["category"] in categories:
            category = categories[expected["category"]]
            extract_content = build_content(parsed, blocks, extract_instruction(category))
            steps.append(("extract", extract_content, extraction_tool(category)))
        else:
            steps.append(("clarify", None, None))
        print(f"\n=== {expected['id']} ({expected['email']}) ===")
        print(f"images: {[(i.index, i.width, i.height) for i in parsed.images]}")
        for name, content, tool in steps:
            calls += repeat
            if content is None:
                print(f"- {name}: one call, text only (the request matches no category)")
                continue
            tokens = _estimate_tokens(content, system, parsed, tool)
            print(f"- {name}: about {tokens:,} input tokens")
            total_tokens += tokens * repeat
    sample = next((e for e in items if e["category"] in categories), None)
    if sample is not None:
        print("\n=== Task text for classifying ===")
        print(classify_instruction(categories))
        print("\n=== Task text for extracting (" + sample["category"] + ") ===")
        print(extract_instruction(categories[sample["category"]]))
    print(
        f"\nA live run of these {len(items)} email(s) x {repeat} repeat(s) is about {calls} calls "
        f"and roughly {total_tokens:,} input tokens (plus the clarification calls and the answers, "
        "which are short: about 150 to 350 output tokens per call)."
    )
    print("Nothing was sent. No network was used.")
    return 0


def live_run(
    items: list[dict], repeat: int, model: str, price_in: float | None, price_out: float | None
) -> int:
    settings, categories = get_settings(), load_categories()
    client = AnthropicClient.from_settings(settings, model)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out_dir = settings.runs_dir / "eval" / stamp
    scores: list[EmailScore] = []
    results: list[dict] = []
    calls: list[CallRecord] = []

    for expected in items:
        for attempt in range(1, repeat + 1):
            run_dir = out_dir / f"{expected['id']}-r{attempt}"
            entry: dict = {"email": expected["id"], "repeat": attempt}
            try:
                parsed = parse_email(
                    (EMAILS_DIR / expected["email"]).read_bytes(), run_dir, expected["email"]
                )
                ai = run_ai_steps(
                    client, parsed, run_dir, categories, threshold=settings.confidence_threshold
                )
                score = score_email(
                    expected,
                    category=ai.classification.category,
                    outcome=ai.outcome,
                    extracted=ai.extracted,
                    injection_flagged=ai.injection_suspected,
                )
                calls += ai.calls
                entry |= {
                    "classification": ai.classification.model_dump(),
                    "outcome": ai.outcome,
                    "flags": ai.flags,
                    "extracted": ai.extracted.model_dump() if ai.extracted else None,
                    "clarification": ai.clarification.model_dump() if ai.clarification else None,
                    "score": asdict(score) | {"passed": score.passed},
                }
                scores.append(score)
                status = "PASS" if score.passed else "FAIL"
                done = f"fields {score.fields_correct}/{score.fields_total}"
                print(f"{expected['id']} r{attempt}: {status}  {done}")
                for problem in [*score.wrong_unflagged, *score.flag_failures, *score.sql_in_values]:
                    print(f"    - {problem}")
            except LLMRequestRejected:
                raise  # it will fail the same way every time: stop instead of repeating it
            except (LLMError, EmailParseError) as error:
                entry["error"] = str(error)
                calls += getattr(error, "records", [])
                print(f"{expected['id']} r{attempt}: ERROR  {error}")
            results.append(entry)

    summary = summarise(scores)
    tokens_in = sum(c.input_tokens for c in calls)
    tokens_out = sum(c.output_tokens for c in calls)
    summary |= {"errors": sum("error" in r for r in results), "calls": len(calls)}
    # A run that failed outright counts against the criteria; it is not just "no data"
    summary["meets_exit_criteria"] = summary["meets_exit_criteria"] and summary["errors"] == 0
    totals = {"input_tokens": tokens_in, "output_tokens": tokens_out}
    if price_in is not None and price_out is not None:
        totals["estimated_cost_usd"] = round(
            tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out, 4
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / "report.json"
    report.write_text(
        json.dumps(
            {
                "model": model,
                "repeat": repeat,
                "summary": summary,
                "tokens": totals,
                "runs": results,
                "calls": [c.model_dump() for c in calls],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n=== Summary ===")
    for key, value in {**summary, **totals}.items():
        print(f"{key}: {value}")
    print(f"Report: {report}")
    return 0 if summary["meets_exit_criteria"] and summary["errors"] == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the AI steps on the sample emails.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="show what would be sent; no network")
    mode.add_argument("--live", action="store_true", help="call Claude (spends credits)")
    parser.add_argument("--model", help="model ID (default: ANTHROPIC_MODEL from config/.env)")
    parser.add_argument("--repeat", type=int, default=3, help="runs per email (default 3)")
    parser.add_argument("--only", nargs="+", default=[], metavar="ID", help="e.g. E02 E04")
    parser.add_argument("--price-in", type=float, help="USD per million input tokens")
    parser.add_argument("--price-out", type=float, help="USD per million output tokens")
    args = parser.parse_args()

    items = load_expected(args.only)
    if not items:
        print("No matching sample emails.")
        return 2
    if args.dry_run:
        return dry_run(items, args.repeat)
    model = args.model or get_settings().anthropic_model
    print(f"LIVE run: model {model}, {len(items)} email(s) x {args.repeat} repeat(s).")
    try:
        return live_run(items, args.repeat, model, args.price_in, args.price_out)
    except LLMError as error:
        print(f"Stopped: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
