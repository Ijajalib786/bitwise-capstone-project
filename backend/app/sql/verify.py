"""Build a script, check it, and try it on the sandbox. The graph nodes of Phase 5 call this.

The sandbox is touched only when the static checks pass, so a script that fails them never
reaches a database.
"""

from dataclasses import dataclass, field

from app.categories.definition import CategoryDefinition
from app.config import Settings
from app.db.sandbox import run_in_sandbox
from app.models.fields import ExtractedData
from app.models.reports import SandboxReport, StaticReport
from app.sql.builder import SqlBuildError, build_script, expected_row_count
from app.sql.checks import run_static_checks


@dataclass
class ScriptResult:
    sql: str | None = None
    build_problems: list[str] = field(default_factory=list)
    static_report: StaticReport | None = None
    sandbox_report: SandboxReport | None = None

    @property
    def ready_for_review(self) -> bool:
        return bool(
            self.sql
            and self.static_report
            and self.static_report.passed
            and self.sandbox_report
            and self.sandbox_report.passed
        )


def prepare_script(
    category: CategoryDefinition,
    extracted: ExtractedData,
    run_id: str,
    *,
    settings: Settings | None = None,
) -> ScriptResult:
    try:
        sql = build_script(category, extracted, run_id)
    except SqlBuildError as error:
        return ScriptResult(build_problems=list(error.problems))
    rows = expected_row_count(category, extracted)
    static = run_static_checks(sql, category, run_id=run_id, expected_rows=rows)
    if not static.passed:
        return ScriptResult(sql=sql, static_report=static)
    sandbox = run_in_sandbox(sql, static, category, rows, settings=settings)
    return ScriptResult(sql=sql, static_report=static, sandbox_report=sandbox)
