"""Show the SQL script, its safety checks and the sandbox trial for a sample email (developer tool).

    .venv\\Scripts\\python.exe scripts\\show_sql.py E02
    ... [--no-sandbox]

Uses the golden answers in data/expected/, so Claude is not called and no credits are spent.
The sandbox trial always ends in a rollback.
"""

import argparse
import json
import sys

from _project import ROOT, use_project_code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email", help="sample id, for example E02")
    parser.add_argument("--no-sandbox", action="store_true", help="stop after the static checks")
    args = parser.parse_args()

    path = ROOT / "data" / "expected" / f"{args.email.upper()}.json"
    if not path.exists():
        print(f"No golden answer at {path.relative_to(ROOT)}")
        return 1

    from app.categories.loader import load_categories
    from app.models.fields import ExtractedData, FieldValue
    from app.sql.builder import SqlBuildError, build_script, expected_row_count
    from app.sql.checks import run_static_checks
    from app.sql.verify import prepare_script

    expected = json.loads(path.read_text(encoding="utf-8"))
    category = load_categories().get(expected.get("category", "chargeback_status_update"))
    if category is None:
        print("This sample is not a category that has SQL yet.")
        return 1

    def value(v):
        return FieldValue(value=v, confidence=1.0, source="golden answer")

    data = ExtractedData(
        shared={k: value(v) for k, v in expected["shared"].items()},
        records=[{k: value(v) for k, v in record.items()} for record in expected["records"]],
    )
    run_id = f"show-{args.email.upper()}"

    try:
        sql = build_script(category, data, run_id)
    except SqlBuildError as error:
        print("The script could not be built:")
        for problem in error.problems:
            print(f"  - {problem}")
        return 1
    print(sql)

    if args.no_sandbox:
        report = run_static_checks(
            sql, category, run_id=run_id, expected_rows=expected_row_count(category, data)
        )
        result = None
        static = report
    else:
        result = prepare_script(category, data, run_id)
        static = result.static_report

    print("Static checks")
    for check in static.checks:
        print(f"  [{'pass' if check.passed else 'FAIL'}] {check.rule}: {check.detail}")

    if result and result.sandbox_report:
        sandbox = result.sandbox_report
        print(f"\nSandbox trial (rolled back): {'passed' if sandbox.passed else 'FAILED'}")
        print(f"  rows expected {sandbox.expected_rows}, changed {sandbox.actual_rows}")
        if sandbox.error:
            print(f"  error: {sandbox.error}")
        for label, rows in (("before", sandbox.before), ("after", sandbox.after)):
            for row in rows:
                print(f"  {label}: " + ", ".join(f"{k}={v}" for k, v in row.items()))
    return 0 if static.passed else 2


if __name__ == "__main__":
    use_project_code()
    sys.exit(main())
