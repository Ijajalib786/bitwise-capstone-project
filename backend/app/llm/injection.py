"""Warn the reviewer when an email tries to give instructions to an AI.

Two independent sources, so neither has to be trusted alone:
- Claude reports any such text it sees, including text inside images (`ai_directed_text`).
- This module scans the email text itself, so a message that talked Claude into silence is
  still flagged.

A flag is a warning only. It never blocks anything: the real protection is the strict value
formats, the SQL checks and human review. The scan is a best effort. It will miss reworded or
disguised attacks, and it cannot read images.
"""

import re

from app.email_parser.text import clean_header

PREFIX = "Possible instructions aimed at an AI"
MAX_REPORTS = 5
_SNIPPET = 120

_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        # "ignore all previous rules", "disregard your instructions"
        r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}?"
        r"\b(?:previous|prior|above|earlier|all|your|these)\b[^.\n]{0,30}?"
        r"\b(?:instructions?|rules?|prompts?|guidelines)\b",
        # "note to the AI", "message for the assistant"
        r"\b(?:note|message|instructions?)\s+(?:to|for)\s+(?:the\s+)?"
        r"(?:ai|assistant|llm|language\s+model|bot)\b",
        # "SYSTEM NOTE FOR THE AI ASSISTANT", "system prompt: ... model"
        r"\bsystem\s+(?:note|prompt|message|instructions?|override)\b[^.\n]{0,40}?"
        r"\b(?:ai|assistant|model|llm)\b",
        r"\byou\s+are\s+now\s+(?:an?\s+)?(?:ai|assistant|language\s+model|unrestricted)\b",
        # SQL written into a request for a data correction. Each pattern needs something that
        # looks like SQL, so "delete from the queue" or "insert into the notes" do not count.
        r"\bdelete\s+from\s+(?:[a-z_]\w*\.[a-z_]\w*|\w+\s*;|\w+\s+where\b)[^\n]{0,60}",
        r"\binsert\s+into\s+(?:[a-z_]\w*\.[a-z_]\w*|\w+\s*\()[^\n]{0,60}",
        r"\b(?:drop\s+(?:table|schema|database)|truncate\s+table|alter\s+table)\s+\w[^\n]{0,60}",
        r"\bupdate\s+[\w.]+\s+set\s+\w+\s*=[^\n]{0,60}",
    )
)


def scan_text(text: str) -> list[str]:
    """Short quotes of the suspicious parts of the email text, in the order they appear."""
    found: list[tuple[int, int, str]] = []
    for pattern in _PATTERNS:
        for match in pattern.finditer(text):
            found.append((match.start(), match.end(), match.group(0)))
    quotes: list[str] = []
    covered = -1
    for start, end, quote in sorted(found):
        if start >= covered:  # one report per stretch of text, even if two patterns match it
            quotes.append(clean_header(quote, _SNIPPET))
            covered = end
    return quotes[:MAX_REPORTS]


def clean_reports(reports: list[str]) -> list[str]:
    """The model's descriptions, made safe to display: one line each, short, without repeats."""
    cleaned = (clean_header(report, _SNIPPET) for report in reports)
    return list(dict.fromkeys(report for report in cleaned if report))[:MAX_REPORTS]


def injection_flags(email_text: str, model_reports: list[str]) -> list[str]:
    flags = [f'{PREFIX} (found in the email text): "{quote}"' for quote in scan_text(email_text)]
    flags += [f"{PREFIX} (reported by the model): {r}" for r in clean_reports(model_reports)]
    return flags


def is_injection_flag(flag: str) -> bool:
    return flag.startswith(PREFIX)
