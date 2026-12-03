"""Create the project's virtual environment (.venv) and install requirements.txt.

Run with any Python 3.10 or newer:

    python scripts/setup_venv.py [--skip-install]

Safe to run again: an existing .venv is reused, never deleted.
"""

import argparse
import subprocess
import sys
import venv

from _project import ROOT, VENV, venv_python


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-install", action="store_true", help="create .venv only")
    args = parser.parse_args()

    if sys.version_info < (3, 10):  # noqa: UP036  (this runs on whatever Python the user has)
        print(f"Python 3.10 or newer is needed; this is {sys.version.split()[0]}.")
        return 1

    python = venv_python()
    if python.exists():
        print("Using existing .venv")
    else:
        print("Creating .venv ...")
        venv.EnvBuilder(with_pip=True).create(VENV)
    subprocess.run([str(python), "--version"], check=True)

    if args.skip_install:
        print("Skipping dependency install.")
    else:
        steps = [
            [str(python), "-m", "pip", "install", "--upgrade", "pip"],
            [str(python), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")],
        ]
        for step in steps:
            if subprocess.run(step).returncode != 0:
                print("Installing dependencies failed.")
                return 1

    activate = (
        r".\.venv\Scripts\Activate.ps1" if sys.platform == "win32" else "source .venv/bin/activate"
    )
    print(f"\nDone. Activate with:  {activate}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
