"""Shared helpers for the scripts in this folder."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
ENV_FILE = ROOT / "config" / ".env"


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def how_to_run(script: str) -> str:
    separator = "\\" if sys.platform == "win32" else "/"
    return f"{venv_python().relative_to(ROOT)} scripts{separator}{script}"


def use_project_code() -> None:
    """Make `import app...` work, or explain what to do instead of failing with a traceback."""
    sys.path.insert(0, str(ROOT / "backend"))
    try:
        import app.config  # noqa: F401
    except ModuleNotFoundError as error:
        print(f"Missing package: {error.name}.")
        if not venv_python().exists():
            print("The virtual environment does not exist yet. Create it with:")
            print("    python scripts/setup_venv.py")
        else:
            print("Run this script with the project's Python, not the system one:")
            print(f"    {how_to_run(Path(sys.argv[0]).name)} ...")
        raise SystemExit(1) from None
