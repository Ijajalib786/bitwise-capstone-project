"""The helper scripts in scripts/ run as plain Python, with the project's Python and offline."""

import subprocess
import sys
from pathlib import Path

import pytest

from app.config import REPO_ROOT

SCRIPTS = REPO_ROOT / "scripts"
SAMPLE = REPO_ROOT / "data" / "emails" / "E01_single_chargeback.eml"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args], capture_output=True, text=True, cwd=REPO_ROOT, timeout=120
    )


def test_no_powershell_scripts_are_left():
    assert sorted(p.name for p in SCRIPTS.glob("*.ps1")) == []


@pytest.mark.parametrize(
    "name", ["setup_venv.py", "seed_db.py", "parse_email.py", "eval_llm.py", "_project.py"]
)
def test_every_script_exists_and_compiles(name):
    source = (SCRIPTS / name).read_text(encoding="utf-8")

    compile(source, name, "exec")


def test_parse_email_script_shows_the_sample(tmp_path: Path):
    result = run("scripts/parse_email.py", str(SAMPLE), "--out", str(tmp_path / "out"))

    assert result.returncode == 0, result.stderr
    assert "Subject     : Chargeback status correction - one case" in result.stdout
    assert (tmp_path / "out" / "images" / "001.png").is_file()


def test_parse_email_script_reports_a_missing_file_without_a_traceback():
    result = run("scripts/parse_email.py", "data/emails/missing.eml")

    assert result.returncode == 2
    assert "Cannot read the file" in result.stdout and "Traceback" not in result.stderr


def test_eval_script_dry_run_makes_no_call_and_live_must_be_asked_for():
    dry = run("scripts/eval_llm.py", "--dry-run", "--repeat", "1", "--only", "E01")
    neither = run("scripts/eval_llm.py")

    assert dry.returncode == 0 and "Nothing was sent" in dry.stdout
    assert neither.returncode == 2 and "--dry-run" in neither.stderr


def test_setup_script_can_describe_itself():
    result = run("scripts/setup_venv.py", "--help")

    assert result.returncode == 0 and "--skip-install" in result.stdout
