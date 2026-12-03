"""Checks against the real sandbox database, connected as the restricted role.

Run with:  python -m pytest -m db   (after scripts/seed_db.py)
Every test ends in a rollback.
"""

import json
from decimal import Decimal

import psycopg
import pytest
from generate_seed import COUNTS

from app.config import REPO_ROOT, get_settings

pytestmark = pytest.mark.db

EXPECTED = [
    json.loads(path.read_text(encoding="utf-8"))
    for path in sorted((REPO_ROOT / "data" / "expected").glob("E*.json"))
]
EMAILED_RECORDS = [record for expected in EXPECTED for record in expected["records"]]


@pytest.fixture
def conn():
    settings = get_settings()
    connection = psycopg.connect(
        host=settings.sandbox_db_host,
        port=settings.sandbox_db_port,
        dbname=settings.sandbox_db_name,
        user=settings.sandbox_db_user,
        password=settings.sandbox_db_password.get_secret_value(),
        connect_timeout=5,
        autocommit=False,
    )
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def test_connected_as_an_unprivileged_role(conn):
    row = conn.execute(
        "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
        "FROM pg_roles WHERE rolname = current_user"
    ).fetchone()

    assert row == (get_settings().sandbox_db_user, False, False, False, False, False)
    memberships = conn.execute(
        "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member "
        "WHERE r.rolname = current_user"
    ).fetchone()[0]
    assert memberships == 0


@pytest.mark.parametrize("table, expected_count", COUNTS.items())
def test_row_counts(conn, table, expected_count):
    assert conn.execute(f"SELECT count(*) FROM ops.{table}").fetchone()[0] == expected_count


@pytest.mark.parametrize("record", EMAILED_RECORDS, ids=[r["case_id"] for r in EMAILED_RECORDS])
def test_emailed_records_match_the_database(conn, record):
    row = conn.execute(
        "SELECT merchant_id, amount, status FROM ops.chargebacks WHERE case_id = %s",
        (record["case_id"],),
    ).fetchone()

    assert row == (record["merchant_id"], Decimal(record["amount"]), record["current_status"])


def test_allowed_update_touches_one_row_per_case_and_rolls_back(conn):
    e02 = next(e for e in EXPECTED if e["id"] == "E02")
    case_ids = [record["case_id"] for record in e02["records"]]
    select = "SELECT case_id, status FROM ops.chargebacks WHERE case_id = ANY(%s) ORDER BY 1"
    before = conn.execute(select, (case_ids,)).fetchall()

    touched = sum(
        conn.execute(
            "UPDATE ops.chargebacks SET status = 'WON', status_reason = 'WON_ON_REPRESENTMENT', "
            "updated_at = now() WHERE case_id = %s AND status = %s",
            (record["case_id"], record["current_status"]),
        ).rowcount
        for record in e02["records"]
    )
    conn.rollback()

    assert touched == e02["expected_rows"]
    assert conn.execute(select, (case_ids,)).fetchall() == before


def test_guard_stops_a_misread_id_that_hits_a_real_row(conn):
    # CB-104278 exists, so the ID alone would "pass" a row count
    sql = "UPDATE ops.chargebacks SET status = 'WON' WHERE case_id = %s"

    assert conn.execute(sql, ("CB-104278",)).rowcount == 1
    conn.rollback()
    guarded = conn.execute(
        sql + " AND merchant_id = %s AND amount = %s", ("CB-104278", "MRC-000012", "487.35")
    )
    assert guarded.rowcount == 0


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE ops.intruder (id int)",
        "CREATE TABLE public.intruder (id int)",
        "CREATE TEMPORARY TABLE intruder (id int)",
        "CREATE SCHEMA intruder",
        "CREATE ROLE intruder",
        "DROP TABLE ops.chargebacks",
        "DROP SCHEMA ops CASCADE",
        "TRUNCATE ops.chargebacks",
        "ALTER TABLE ops.chargebacks ADD COLUMN intruder int",
        "DELETE FROM ops.chargebacks WHERE case_id = 'CB-104501'",
        "INSERT INTO ops.chargebacks (case_id) VALUES ('CB-999999')",
        "UPDATE ops.chargebacks SET amount = 1 WHERE case_id = 'CB-104501'",
        "UPDATE ops.chargebacks SET merchant_id = 'MRC-000001' WHERE case_id = 'CB-104501'",
        "UPDATE ops.chargebacks SET case_id = 'CB-999999' WHERE case_id = 'CB-104501'",
        "UPDATE ops.disputes SET status = 'CLOSED'",
        "UPDATE ops.reserves SET status = 'RELEASED'",
        "UPDATE ops.ach_returns SET return_code = 'R01'",
        "UPDATE ops.merchants SET status = 'CLOSED'",
        "COPY ops.merchants TO PROGRAM 'true'",
    ],
)
def test_statement_is_denied(conn, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)


def test_invalid_status_rejected_by_constraint(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE ops.chargebacks SET status = 'DONE' WHERE case_id = 'CB-104501'")


@pytest.mark.parametrize(
    "setting, expected",
    [("statement_timeout", "5s"), ("lock_timeout", "2s"), ("search_path", "ops")],
)
def test_role_limits_are_applied(conn, setting, expected):
    assert conn.execute(f"SHOW {setting}").fetchone()[0] == expected
