"""Try the optional services with one harmless test message each.

Nothing is sent unless you ask for it with a flag:
    .\\.venv\\Scripts\\python.exe scripts\\check_integrations.py --langfuse   # one test trace
    .\\.venv\\Scripts\\python.exe scripts\\check_integrations.py --teams      # one sample message
The messages contain made-up data only (run ID "check-0001").
"""

import argparse
import sys

from _project import use_project_code

use_project_code()

from app.config import get_settings  # noqa: E402
from app.models.state import RequestState  # noqa: E402
from app.notify.teams import TeamsNotifier  # noqa: E402
from app.observability.langfuse_utils import LangfuseTracer, make_tracer  # noqa: E402

RUN_ID = "check-0001"


def check_langfuse() -> bool:
    tracer = make_tracer(get_settings())
    if not isinstance(tracer, LangfuseTracer):
        print(
            "Langfuse: LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are not both set in config/.env."
        )
        return False
    state = RequestState(run_id=RUN_ID)
    with tracer.node(RUN_ID, "integration_check") as span:
        span.finish(state)
    tracer.scores(state)
    tracer.shutdown()
    print(f"Langfuse: sent one test trace for run '{RUN_ID}'. Look for it in the Langfuse UI.")
    return True


def check_teams() -> bool:
    settings = get_settings()
    url = settings.teams_webhook_url.get_secret_value()
    if not url:
        print("Teams: TEAMS_WEBHOOK_URL is not set in config/.env.")
        return False
    notifier = TeamsNotifier(url, settings.app_base_url)
    summary = {
        "run_id": RUN_ID,
        "category": "chargeback_status_update",
        "rows": 1,
        "flags": 0,
        "status": "awaiting_review",
    }
    if notifier.send("review_pending", summary):
        print("Teams: the sample message was accepted.")
        return True
    print("Teams: the message was not accepted (check the webhook address).")
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--langfuse", action="store_true", help="send one test trace")
    parser.add_argument("--teams", action="store_true", help="send one sample Teams message")
    args = parser.parse_args()
    if not (args.langfuse or args.teams):
        print("Nothing to do: pass --langfuse and/or --teams. Nothing was sent.")
        return 0
    results = []
    if args.langfuse:
        results.append(check_langfuse())
    if args.teams:
        results.append(check_teams())
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
