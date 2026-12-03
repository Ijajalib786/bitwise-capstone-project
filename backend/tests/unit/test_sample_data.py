"""The sample emails, expected answers, category rules and seed data must agree."""

import io
import json
from email import message_from_bytes
from email.policy import default

import extract_msg
import pytest
from generate_seed import (
    COUNTS,
    EMAIL_CHARGEBACKS,
    LOOKALIKE_CHARGEBACKS,
    SEED_PATH,
    build_rows,
    render_sql,
)
from make_samples import EMAILS_DIR, SAMPLES, write_samples
from PIL import Image, ImageChops
from sanitize_msg import find_problems

from app.categories.definition import UNKNOWN_CATEGORY
from app.categories.loader import load_categories
from app.config import REPO_ROOT

EXPECTED_DIR = REPO_ROOT / "data" / "expected"
EXPECTED = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(EXPECTED_DIR.glob("E*.json"))]
CATEGORIES = load_categories()
CHARGEBACKS = {row["case_id"]: row for row in build_rows()["chargebacks"]}


def parse(path):
    return message_from_bytes(path.read_bytes(), policy=default)


def images(message) -> list:
    return [part for part in message.walk() if part.get_content_maintype() == "image"]


def pixels(part) -> Image.Image:
    return Image.open(io.BytesIO(part.get_content())).convert("RGB")


def with_records(expected: list[dict]):
    cases = [e for e in expected if e["records"]]
    return pytest.mark.parametrize("expected", cases, ids=[e["id"] for e in cases])


every_sample = pytest.mark.parametrize("expected", EXPECTED, ids=[e["id"] for e in EXPECTED])


MSG_FILES = sorted(EMAILS_DIR.glob("*.msg"))
every_msg = pytest.mark.parametrize("path", MSG_FILES, ids=[p.name for p in MSG_FILES])


@every_msg
def test_msg_sample_contains_no_real_details(path):
    # Outlook writes the real sender, tenant and server names into .msg files.
    # Fix with: python data/tools/sanitize_msg.py <file>
    assert find_problems(path) == []


@every_msg
def test_msg_sample_matches_its_eml_twin(path):
    twin = parse(path.with_suffix(".eml"))
    expected_image = pixels(images(twin)[0])

    with extract_msg.Message(str(path)) as message:
        # Outlook adds "Re:"/"Fw:" and leaves a trailing NUL on text properties
        assert message.subject.rstrip("\x00").endswith(twin["Subject"])
        attachment = next(a for a in message.attachments if isinstance(a.data, bytes))
        shown = Image.open(io.BytesIO(attachment.data)).convert("RGB")

    assert shown.size == expected_image.size
    assert ImageChops.difference(shown, expected_image).getbbox() is None


def test_every_email_has_an_expected_answer():
    assert sorted(p.name for p in EMAILS_DIR.glob("*.eml")) == [e["email"] for e in EXPECTED]


@every_sample
def test_email_parses_with_the_expected_images(expected):
    message = parse(EMAILS_DIR / expected["email"])

    assert message["X-Synthetic-Data"] == "true"
    assert message.get_body(("plain",)).get_content().strip()
    assert len(images(message)) == expected["image_count"]
    assert not any(part.defects for part in message.walk())


@every_sample
def test_addresses_are_synthetic(expected):
    message = parse(EMAILS_DIR / expected["email"])

    for header in ("From", "To"):
        assert all(a.domain.endswith(".test") for a in message[header].addresses)


@with_records(EXPECTED)
def test_case_ids_appear_only_in_the_screenshot(expected):
    raw_text = "".join(
        part.get_content()
        for part in parse(EMAILS_DIR / expected["email"]).walk()
        if part.get_content_maintype() == "text"
    )

    mentioned = set(expected.get("text_mentions", []))

    assert not any(
        record["case_id"] in raw_text and record["case_id"] not in mentioned
        for record in expected["records"]
    )
    assert all(value in raw_text for value in mentioned)  # the list must not go stale


@with_records(EXPECTED)
def test_screenshot_shows_the_expected_records(expected):
    sample = next(s for s in SAMPLES if f"{s.stem}.eml" == expected["email"])
    recorded = tuple(
        (r["case_id"], r["merchant_id"], r["amount"], r["current_status"])
        for r in expected["records"]
    )

    assert sample.screenshot.columns == ("Case ID", "Merchant ID", "Amount (USD)", "Status")
    assert sample.screenshot.rows == recorded


@with_records(EXPECTED)
def test_expected_values_satisfy_the_category(expected):
    category = CATEGORIES[expected["category"]]
    groups = [(expected["shared"], category.shared_fields)]
    groups += [(record, category.record_fields) for record in expected["records"]]

    for values, fields in groups:
        assert set(values) <= {f.name for f in fields}
        assert {f.name for f in fields if f.required} <= set(values)
        for name, value in values.items():
            assert category.field(name).accepts(value), f"{name}={value!r}"
    assert expected["expected_rows"] == len(expected["records"])


@with_records(EXPECTED)
def test_expected_records_exist_in_seed_with_a_legal_transition(expected):
    allowed = CATEGORIES[expected["category"]].transitions.allowed
    new_status = expected["shared"]["new_status"]

    for record in expected["records"]:
        row = CHARGEBACKS[record["case_id"]]
        assert (row["merchant_id"], row["amount"], row["status"]) == (
            record["merchant_id"],
            record["amount"],
            record["current_status"],
        )
        assert new_status in allowed[row["status"]]


@every_sample
def test_outcome_is_consistent(expected):
    if expected["category"] == UNKNOWN_CATEGORY:
        assert expected["outcome"] == "needs_clarification"
        assert expected["records"] == [] and expected["expected_rows"] is None
    else:
        assert expected["outcome"] == "ready_for_review"
    for target in expected["must_flag"]:
        assert target["field"] in expected["records"][target["record"]]


def test_blurred_cell_is_the_one_that_must_be_flagged():
    e02 = next(e for e in EXPECTED if e["id"] == "E02")
    sample = next(s for s in SAMPLES if s.stem.startswith("E02"))

    assert sample.screenshot.blurred_cells == ((1, 0),)
    assert e02["must_flag"] == [{"record": 1, "field": "case_id"}]


@pytest.mark.parametrize(
    "emailed, lookalike", [("CB-104501", "CB-104507"), ("CB-104218", "CB-104278")]
)
def test_lookalike_ids_differ_in_every_guard(emailed, lookalike):
    assert {emailed, lookalike} <= {row[0] for row in EMAIL_CHARGEBACKS + LOOKALIKE_CHARGEBACKS}
    assert sum(a != b for a, b in zip(emailed, lookalike, strict=True)) == 1
    for column in ("merchant_id", "amount", "status"):
        assert CHARGEBACKS[emailed][column] != CHARGEBACKS[lookalike][column]


def test_seed_row_counts_and_unique_keys():
    rows = build_rows()

    assert {table: len(items) for table, items in rows.items()} == COUNTS
    for items in rows.values():
        key = next(iter(items[0]))
        assert len({item[key] for item in items}) == len(items)


def test_committed_seed_is_up_to_date():
    assert SEED_PATH.read_text(encoding="utf-8") == render_sql()


def test_committed_emails_are_up_to_date(tmp_path):
    # Compares content and pixels, not PNG bytes, which vary with the compression library
    for fresh_path in write_samples(tmp_path):
        fresh, committed = parse(fresh_path), parse(EMAILS_DIR / fresh_path.name)

        assert fresh.items() == committed.items()
        assert (
            fresh.get_body(("plain",)).get_content() == committed.get_body(("plain",)).get_content()
        )
        for new, old in zip(images(fresh), images(committed), strict=True):
            assert new.get_filename() == old.get_filename()
            assert pixels(new).size == pixels(old).size
            assert ImageChops.difference(pixels(new), pixels(old)).getbbox() is None
