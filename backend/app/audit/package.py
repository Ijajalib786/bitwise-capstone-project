"""The final package of an approved run: the checked script and the JSON execution report."""

import re
from pathlib import Path

from app.models.reports import ExecutionReport

_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def write_package(run_dir: Path, report: ExecutionReport) -> Path:
    """Write `package/<run_id>.sql` and `package/report.json`. Returns the package folder.

    The SQL is exactly the script that passed the checks. It ends with ROLLBACK: changing that
    to COMMIT is a deliberate manual edit by the reviewer.
    """
    if not _RUN_ID.fullmatch(report.run_id):
        raise ValueError("The run ID is not in a safe format.")
    folder = run_dir / "package"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{report.run_id}.sql").write_text(report.sql, encoding="utf-8", newline="\n")
    (folder / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return folder
