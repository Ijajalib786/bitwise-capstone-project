"""Trial run of a checked script on the synthetic sandbox database. It never commits.

The database role cannot stop a commit, so this module owns the transaction: it sends only the
SELECT and UPDATE statements (regenerated from the parsed script, never the script's own BEGIN,
ROLLBACK or COMMIT), then rolls back and reads the data again to prove nothing changed.
"""

import ipaddress
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.categories.definition import CategoryDefinition
from app.config import Settings, get_settings
from app.models.reports import SandboxReport, StaticReport, sql_digest
from app.sql.checks import parse_script

# Written into the schema by db/schema.sql. A database without it is not the sandbox.
SANDBOX_MARKER = "scriptsmith synthetic sandbox"


class SandboxRefused(Exception):
    """The script was not checked, or was changed after checking. Nothing was run."""


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _rows(cursor: psycopg.Cursor) -> list[dict[str, Any]]:
    return [{k: _json_safe(v) for k, v in row.items()} for row in cursor.fetchall()]


def _connect(settings: Settings) -> psycopg.Connection:
    options: dict[str, Any] = {
        "host": settings.sandbox_db_host,
        "port": settings.sandbox_db_port,
        "dbname": settings.sandbox_db_name,
        "user": settings.sandbox_db_user,
        "password": settings.sandbox_db_password.get_secret_value(),
        "connect_timeout": 5,
        "autocommit": False,
        "row_factory": dict_row,
    }
    try:
        ipaddress.ip_address(settings.sandbox_db_host)
        options["hostaddr"] = settings.sandbox_db_host  # no name lookup for an address
    except ValueError:
        pass
    return psycopg.connect(**options)


def _check_identity(conn: psycopg.Connection, settings: Settings, marker: str) -> str | None:
    row = conn.execute(
        "SELECT current_user AS who, current_database() AS db, "
        "(SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS super, "
        "obj_description('ops'::regnamespace, 'pg_namespace') AS marker"
    ).fetchone()
    if row["who"] != settings.sandbox_db_user or row["db"] != settings.sandbox_db_name:
        return "Refused: the connection is not the configured sandbox login."
    if row["super"]:
        return "Refused: the sandbox login must not be a superuser."
    if row["marker"] != marker:
        return "Refused: this database is not marked as the ScriptSmith sandbox."
    return None


def _failed(sql: str, expected_rows: int, message: str, **extra: Any) -> SandboxReport:
    return SandboxReport(
        sql_sha256=sql_digest(sql),
        expected_rows=expected_rows,
        actual_rows=0,
        error=message,
        **extra,
    )


def run_in_sandbox(
    sql: str,
    static_report: StaticReport,
    category: CategoryDefinition,
    expected_rows: int,
    *,
    settings: Settings | None = None,
    marker: str = SANDBOX_MARKER,
) -> SandboxReport:
    """Run a statically checked script inside a transaction that is always rolled back."""
    digest = sql_digest(sql)
    if not static_report.passed or static_report.sql_sha256 != digest:
        raise SandboxRefused("The script has not passed the static checks, or was changed since.")
    script = parse_script(sql)
    if script is None:
        raise SandboxRefused("The script could not be read.")
    allowed = {"select", "update", "begin", "rollback"}
    if script.extras or any(kind not in allowed for kind in script.kinds):
        raise SandboxRefused("The script holds a statement that is not allowed.")
    # Only reads and the checked updates are sent. The runner's own rollback ends the run.
    statements = [
        (kind, node.sql(dialect="postgres"))
        for kind, node in zip(script.kinds, script.statements, strict=True)
        if kind in {"select", "update"}
    ]

    settings = settings or get_settings()
    try:
        conn = _connect(settings)
    except psycopg.Error:
        return _failed(sql, expected_rows, "The sandbox database could not be reached.")

    before: list[dict[str, Any]] = []
    after: list[dict[str, Any]] = []
    counts: list[int] = []
    error: str | None = None
    try:
        error = _check_identity(conn, settings, marker)
        if error is None:
            try:
                selects = 0
                for kind, text in statements:
                    cursor = conn.execute(text)
                    if kind == "update":
                        counts.append(cursor.rowcount)
                    elif selects == 0:
                        before, selects = _rows(cursor), 1
                    else:
                        after = _rows(cursor)
            except psycopg.Error as exc:
                message = (exc.diag.message_primary or "database error")[:200]
                error = f"The database refused the script ({type(exc).__name__}): {message}"
            finally:
                conn.rollback()  # always; this module never commits
        if error is None:
            # Prove the rollback: read the rows again in a fresh transaction
            try:
                reread = _rows(conn.execute(statements[0][1]))
            finally:
                conn.rollback()
            if reread != before:
                error = "The data changed after the rollback. Stop and check the sandbox."
    except psycopg.Error as exc:
        error = f"The sandbox run failed ({type(exc).__name__})."
    finally:
        conn.close()

    if error is None:
        wrong = [i + 1 for i, n in enumerate(counts) if n != 1]
        if wrong:
            error = f"UPDATE {', '.join(map(str, wrong))} did not change exactly one row."
    return SandboxReport(
        sql_sha256=digest,
        expected_rows=expected_rows,
        actual_rows=sum(max(n, 0) for n in counts),
        before=before,
        after=after,
        error=error,
    )
