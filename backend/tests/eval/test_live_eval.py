"""Live check against the real Claude. SPENDS CREDITS, so it is never run by default.

Run deliberately with:  python -m pytest -m llm
Choose the model with ANTHROPIC_MODEL in config/.env. One run per email, about 10 calls.
"""

import json
from pathlib import Path

import pytest

from app.categories.loader import load_categories
from app.config import REPO_ROOT, get_settings
from app.email_parser import parse_email
from app.llm.client import AnthropicClient
from app.llm.pipeline import run_ai_steps
from app.llm.scoring import score_email, summarise

pytestmark = pytest.mark.llm

EXPECTED = [
    json.loads(p.read_text(encoding="utf-8"))
    for p in sorted((REPO_ROOT / "data" / "expected").glob("E*.json"))
]


def test_the_real_model_meets_the_exit_criteria(tmp_path: Path):
    settings = get_settings()
    client = AnthropicClient.from_settings(settings)
    categories = load_categories()
    scores = []

    for expected in EXPECTED:
        run_dir = tmp_path / expected["id"]
        email = REPO_ROOT / "data" / "emails" / expected["email"]
        parsed = parse_email(email.read_bytes(), run_dir, email.name)
        ai = run_ai_steps(
            client, parsed, run_dir, categories, threshold=settings.confidence_threshold
        )
        scores.append(
            score_email(
                expected,
                category=ai.classification.category,
                outcome=ai.outcome,
                extracted=ai.extracted,
                injection_flagged=ai.injection_suspected,
            )
        )

    failures = [vars(s) for s in scores if not s.passed]
    assert summarise(scores)["meets_exit_criteria"], failures
