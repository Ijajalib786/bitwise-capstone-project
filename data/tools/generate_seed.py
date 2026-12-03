"""Generate db/seed.sql: synthetic, deterministic sandbox data.

Run from the repository root:  python data/tools/generate_seed.py
Same code, same output: a fixed random seed and fixed dates, never "today".
"""

import random
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_PATH = REPO_ROOT / "db" / "seed.sql"

RANDOM_SEED = 20261129
BASE_DATE = date(2026, 6, 1)

COUNTS = {
    "merchants": 25,
    "transactions": 600,
    "chargebacks": 80,
    "disputes": 80,
    "reserves": 40,
    "ach_returns": 60,
}

# Chargebacks that sample emails refer to. Do not change without updating data/expected/.
# (case_id, merchant_id, amount, status)
EMAIL_CHARGEBACKS = [
    ("CB-104501", "MRC-000007", "249.99", "REPRESENTMENT"),  # E01
    ("CB-104193", "MRC-000012", "1250.00", "LOST"),  # E02
    ("CB-104218", "MRC-000012", "487.35", "LOST"),  # E02, blurred in the screenshot
    ("CB-104226", "MRC-000012", "92.10", "REPRESENTMENT"),  # E02 and E04
    ("CB-104702", "MRC-000009", "330.00", "REPRESENTMENT"),  # E05
]

# Real rows whose IDs differ from an emailed ID by one easily misread digit. They differ in
# merchant, amount and status, so a misread ID can only be caught by the guard columns.
LOOKALIKE_CHARGEBACKS = [
    ("CB-104507", "MRC-000015", "318.40", "OPEN"),  # looks like CB-104501
    ("CB-104278", "MRC-000019", "913.00", "OPEN"),  # looks like CB-104218
]

FIXED_CHARGEBACKS = EMAIL_CHARGEBACKS + LOOKALIKE_CHARGEBACKS

_NAME_FIRST = ["Sample", "Mock", "Example", "Demo", "Placeholder"]
_NAME_SECOND = ["Orchard", "Harbor", "Lantern", "Meadow", "Compass"]
_NAME_LAST = ["Goods", "Supply", "Outfitters", "Market", "Studio"]

_CHARGEBACK_REASONS = ["FRAUD", "NOT_RECEIVED", "NOT_AS_DESCRIBED", "CREDIT_NOT_PROCESSED"]
_ACH_CODES = [
    ("R01", "INSUFFICIENT_FUNDS"),
    ("R02", "ACCOUNT_CLOSED"),
    ("R03", "INVALID_ACCOUNT"),
    ("R10", "UNAUTHORIZED"),
    ("R06", "ADMINISTRATIVE"),
]


def _money(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _cents(amount: str) -> int:
    whole, fraction = amount.split(".")
    return int(whole) * 100 + int(fraction)


def _day(offset: int) -> str:
    return (BASE_DATE + timedelta(days=offset)).isoformat()


def _timestamp(day: str) -> str:
    return f"{day} 12:00:00+00"


def _unique_ids(rng: random.Random, prefix: str, count: int, reserved: set[str]) -> list[str]:
    ids: list[str] = []
    taken = set(reserved)
    while len(ids) < count:
        candidate = f"{prefix}-{rng.randrange(100000, 110000):06d}"
        if candidate not in taken:
            taken.add(candidate)
            ids.append(candidate)
    return ids


def build_rows() -> dict[str, list[dict[str, object]]]:
    rng = random.Random(RANDOM_SEED)

    names = [f"{a} {b} {c}" for a in _NAME_FIRST for b in _NAME_SECOND for c in _NAME_LAST]
    merchants = [
        {
            "merchant_id": f"MRC-{number:06d}",
            "name": name,
            "status": "SUSPENDED" if number % 11 == 0 else "ACTIVE",
            "created_date": _day(-rng.randrange(100, 900)),
        }
        for number, name in enumerate(rng.sample(names, COUNTS["merchants"]), start=1)
    ]
    merchant_ids = [m["merchant_id"] for m in merchants]

    transactions: list[dict[str, object]] = []

    def add_transaction(merchant_id: str, cents: int) -> dict[str, object]:
        row = {
            "transaction_id": f"TXN-{len(transactions) + 1:08d}",
            "merchant_id": merchant_id,
            "amount": _money(cents),
            "currency": "USD",
            "transaction_date": _day(rng.randrange(0, 90)),
        }
        transactions.append(row)
        return row

    # One matching transaction for each hand-written chargeback, then random ones
    fixed_transactions = [add_transaction(m, _cents(a)) for _, m, a, _ in FIXED_CHARGEBACKS]
    while len(transactions) < COUNTS["transactions"]:
        add_transaction(rng.choice(merchant_ids), rng.randrange(500, 250000))
    random_transactions = transactions[len(fixed_transactions) :]

    def chargeback(case_id, txn, status):
        received = _day(rng.randrange(90, 140))
        return {
            "case_id": case_id,
            "transaction_id": txn["transaction_id"],
            "merchant_id": txn["merchant_id"],
            "amount": txn["amount"],
            "currency": "USD",
            "reason_code": rng.choice(_CHARGEBACK_REASONS),
            "status": status,
            "status_reason": "WON_ON_REPRESENTMENT" if status == "WON" else None,
            "received_date": received,
            "updated_at": _timestamp(received),
        }

    chargebacks = [
        chargeback(case_id, txn, status)
        for (case_id, _, _, status), txn in zip(FIXED_CHARGEBACKS, fixed_transactions, strict=True)
    ]
    reserved = {row[0] for row in FIXED_CHARGEBACKS}
    for case_id in _unique_ids(rng, "CB", COUNTS["chargebacks"] - len(chargebacks), reserved):
        status = rng.choice(["OPEN", "REPRESENTMENT", "WON", "LOST"])
        chargebacks.append(chargeback(case_id, rng.choice(random_transactions), status))

    disputes: list[dict[str, object]] = []
    for dispute_id in _unique_ids(rng, "DSP", COUNTS["disputes"], set()):
        txn = rng.choice(random_transactions)
        status = rng.choice(["OPEN", "UNDER_REVIEW", "RESOLVED", "CLOSED"])
        opened = _day(rng.randrange(90, 140))
        disputes.append(
            {
                "dispute_id": dispute_id,
                "transaction_id": txn["transaction_id"],
                "merchant_id": txn["merchant_id"],
                "dispute_amount": txn["amount"],
                "currency": "USD",
                "status": status,
                "duplicate_of": None,
                "closure_reason": "WITHDRAWN" if status == "CLOSED" else None,
                "opened_date": opened,
                "updated_at": _timestamp(opened),
            }
        )
    # Open pairs on the same transaction, for the Duplicate Case Closure category later
    for original, copy in zip(disputes[0:5], disputes[5:10], strict=True):
        for key in ("transaction_id", "merchant_id", "dispute_amount"):
            copy[key] = original[key]
        for row in (original, copy):
            row["status"], row["closure_reason"] = "OPEN", None

    reserves = []
    for reserve_id in _unique_ids(rng, "RSV", COUNTS["reserves"], set()):
        held = rng.randrange(0, 100)
        released = rng.random() < 0.3
        release_date = _day(held + rng.randrange(10, 60)) if released else None
        reserves.append(
            {
                "reserve_id": reserve_id,
                "merchant_id": rng.choice(merchant_ids),
                "reserve_amount": _money(rng.randrange(10000, 2500000)),
                "currency": "USD",
                "status": "RELEASED" if released else "HELD",
                "held_date": _day(held),
                "release_date": release_date,
                "updated_at": _timestamp(release_date or _day(held)),
            }
        )

    ach_returns = []
    for return_id in _unique_ids(rng, "ACH", COUNTS["ach_returns"], set()):
        txn = rng.choice(random_transactions)
        code, category = rng.choice(_ACH_CODES)
        returned = _day(rng.randrange(90, 140))
        ach_returns.append(
            {
                "return_id": return_id,
                "transaction_id": txn["transaction_id"],
                "merchant_id": txn["merchant_id"],
                "return_code": code,
                "return_category": category,
                "amount": txn["amount"],
                "currency": "USD",
                "return_date": returned,
                "updated_at": _timestamp(returned),
            }
        )

    return {
        "merchants": merchants,
        "transactions": transactions,
        "chargebacks": chargebacks,
        "disputes": disputes,
        "reserves": reserves,
        "ach_returns": ach_returns,
    }


def _literal(value: object) -> str:
    if value is None:
        return "NULL"
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def render_sql() -> str:
    lines = [
        "-- GENERATED by data/tools/generate_seed.py. Do not edit by hand.",
        "-- All data is synthetic.",
    ]
    # Insert order satisfies the foreign keys. Disputes reference no other dispute yet.
    for table, rows in build_rows().items():
        columns = list(rows[0])
        values = ",\n".join(
            "    (" + ", ".join(_literal(row[column]) for column in columns) + ")" for row in rows
        )
        lines.append(f"\nINSERT INTO ops.{table} ({', '.join(columns)}) VALUES\n{values};")
    return "\n".join(lines) + "\n"


def main() -> None:
    SEED_PATH.write_text(render_sql(), encoding="utf-8", newline="\n")
    print(f"Wrote {SEED_PATH.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
