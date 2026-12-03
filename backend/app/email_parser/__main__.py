"""Developer tool: show how an email is parsed.

    .venv\\Scripts\\python.exe scripts\\parse_email.py data\\emails\\E02_three_cases_blurred.eml

Writes the verified images to a folder (default: data/runs/dev-parse/<file name>), replacing
that folder's previous contents, and prints what the agent would receive.
"""

import argparse
import shutil
import sys
from pathlib import Path

from app.config import get_settings
from app.email_parser.errors import EmailParseError
from app.email_parser.parse import parse_email


def main() -> int:
    parser = argparse.ArgumentParser(description="Show how an email is parsed.")
    parser.add_argument("file", type=Path, help="a .eml or .msg file")
    parser.add_argument("--out", type=Path, help="folder for the extracted images")
    args = parser.parse_args()

    dev_root = get_settings().runs_dir / "dev-parse"
    out = args.out or dev_root / args.file.stem
    if out.exists():
        if dev_root.resolve() not in out.resolve().parents:
            print(f"Refusing to replace {out}: choose a folder that does not exist yet.")
            return 2
        shutil.rmtree(out)  # only ever inside the dev-parse folder

    try:
        result = parse_email(args.file.read_bytes(), out, args.file.name)
    except OSError as error:
        print(f"Cannot read the file: {error.strerror}")
        return 2
    except EmailParseError as error:
        print(f"Cannot parse: {error}")
        return 1

    email = result.email
    print(f"Format      : {email.format}")
    print(f"Subject     : {email.subject}")
    print(f"From        : {email.sender}")
    print(f"Date        : {email.received_at}")
    print(f"Message-ID  : {email.message_id}")
    print(f"\nText ({len(email.body_text)} characters):\n{email.body_text}\n")
    print(f"Images ({len(result.images)}):")
    for image in result.images:
        where = "inline" if image.inline else "attachment"
        print(
            f"  image:{image.index}  {image.path}  {image.width}x{image.height}  "
            f"{image.size_bytes:,} bytes  {where}  sha256 {image.sha256[:12]}  "
            f"(sent as {image.display_name!r})"
        )
    for item in result.skipped:
        print(f"Skipped {item.kind}: {item.name or '-'}: {item.reason}")
    for warning in result.warnings:
        print(f"Warning: {warning}")
    print(f"\nImages written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
