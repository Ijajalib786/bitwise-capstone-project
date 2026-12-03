"""Evaluate the Claude steps on the sample emails.

    .venv\\Scripts\\python.exe scripts\\eval_llm.py --dry-run
    .venv\\Scripts\\python.exe scripts\\eval_llm.py --live --model claude-sonnet-5-5 --repeat 3

--dry-run shows what would be sent and makes no network call. --live calls Claude and SPENDS
CREDITS. Other options: --only E02 E04, --price-in X --price-out Y (US dollars per million
tokens, for a cost estimate).
"""

import sys

from _project import use_project_code

if __name__ == "__main__":
    use_project_code()
    from app.llm.eval import main

    sys.exit(main())
