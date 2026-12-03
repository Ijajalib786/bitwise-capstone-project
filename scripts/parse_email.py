"""Show how an email file is parsed (developer tool).

    .venv\\Scripts\\python.exe scripts\\parse_email.py data\\emails\\E02_three_cases_blurred.eml
    ... [--out <folder>]

Prints the text, headers and verified images the agent would receive, and saves the images.
"""

import sys

from _project import use_project_code

if __name__ == "__main__":
    use_project_code()
    from app.email_parser.__main__ import main

    sys.exit(main())
