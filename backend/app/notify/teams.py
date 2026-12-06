"""Teams messages about a run: review pending, approved, rejected, clarification drafted.

A message carries only the run ID, category, row and flag counts, status and a link. It never
carries email text or SQL. Sending is best effort with retries, and a failure never touches the
run. The webhook address is never logged or returned.
"""

import logging
import re
import time
from collections.abc import Callable
from typing import Any, Literal

import httpx2

from app.config import is_allowed_teams_url

log = logging.getLogger("scriptsmith.teams")

Kind = Literal["review_pending", "approved", "rejected", "clarification_drafted"]
_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

_TITLES: dict[str, tuple[str, str]] = {
    "review_pending": ("Review needed", "Attention"),
    "approved": ("Approved", "Good"),
    "rejected": ("Rejected", "Warning"),
    "clarification_drafted": ("Clarification drafted", "Accent"),
}


class Notifier:
    """The do-nothing notifier, used when no webhook is set."""

    enabled = False

    def send(self, kind: Kind, summary: dict[str, Any]) -> bool:
        return False


class TeamsNotifier(Notifier):
    enabled = True

    def __init__(
        self,
        url: str,
        base_url: str,
        *,
        client: httpx2.Client | None = None,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not is_allowed_teams_url(url):
            raise ValueError("The Teams webhook address is not allowed.")
        self._url = url
        self._base = base_url.rstrip("/")
        self._client = client or httpx2.Client(timeout=10.0)
        self._attempts = attempts
        self._sleep = sleep

    def build(self, kind: Kind, summary: dict[str, Any]) -> dict[str, Any]:
        run_id = str(summary["run_id"])
        if not _RUN_ID.fullmatch(run_id):
            raise ValueError("The run ID is not in a safe format.")
        title, colour = _TITLES[kind]
        facts = [
            ("Run", run_id),
            ("Type", str(summary.get("category") or "unknown")),
            ("Rows", str(summary.get("rows", 0))),
            ("Flags", str(summary.get("flags", 0))),
            ("Status", str(summary.get("status", ""))),
        ]
        link = f"{self._base}/requests/{run_id}"
        card = {
            "type": "AdaptiveCard",
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "version": "1.4",
            "body": [
                {"type": "TextBlock", "text": f"ScriptSmith: {title}", "weight": "Bolder",
                 "size": "Medium", "color": colour},
                {"type": "FactSet", "facts": [{"title": k, "value": v} for k, v in facts]},
            ],
            "actions": [
                {"type": "Action.OpenUrl", "title": "Open", "url": link}
            ],
        }  # fmt: skip
        return {
            "type": "message",
            "attachments": [
                {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
            ],
        }

    def send(self, kind: Kind, summary: dict[str, Any]) -> bool:
        """True if Teams accepted the message. Never raises."""
        try:
            payload = self.build(kind, summary)
        except Exception as error:
            log.warning("Teams message not built: %s", type(error).__name__)
            return False
        for attempt in range(self._attempts):
            try:
                response = self._client.post(self._url, json=payload)
                if response.status_code < 300:
                    return True
                retry = response.status_code == 429 or response.status_code >= 500
                if not retry:
                    log.warning("Teams refused the message (%s)", response.status_code)
                    return False
            except Exception as error:  # network trouble; the address is not logged
                log.warning("Teams call failed: %s", type(error).__name__)
            if attempt + 1 < self._attempts:
                self._sleep(2**attempt)  # 1 s, 2 s, ...
        return False


def make_notifier(url: str, base_url: str) -> Notifier:
    return TeamsNotifier(url, base_url) if url else Notifier()
