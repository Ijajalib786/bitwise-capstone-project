import copy

import pytest
import yaml
from pydantic import ValidationError

from app.categories.loader import DEFINITIONS_DIR, load_categories, load_category

CHARGEBACK_PATH = DEFINITIONS_DIR / "chargeback_status_update.yaml"


def raw_definition() -> dict:
    return yaml.safe_load(CHARGEBACK_PATH.read_text(encoding="utf-8"))


def write(tmp_path, data: dict):
    path = tmp_path / "chargeback_status_update.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_shipped_definitions_load():
    chargeback = load_categories()["chargeback_status_update"]

    assert chargeback.key_field.name == "case_id"
    assert [f.name for f in chargeback.guard_fields] == ["merchant_id", "amount", "current_status"]
    assert chargeback.approved_tables == ("ops.chargebacks",)
    assert chargeback.target_table == "ops.chargebacks"
    assert chargeback.touch_columns == ("updated_at",)
    assert [f.name for f in chargeback.change_fields] == ["new_status", "reason_code"]
    assert chargeback.update_columns == ("status", "status_reason", "updated_at")


def set_path(data, path, value):
    for step in path[:-1]:
        data = data[step]
    data[path[-1]] = value


@pytest.mark.parametrize(
    "path, value",
    [
        (["name"], "unknown"),
        (["approved_tables"], ["public.users"]),
        (["approved_tables"], []),
        (["target_table"], "ops.merchants"),  # not one of the approved tables
        (["target_table"], "public.users"),
        (["touch_columns"], ["updated_at", "updated_at"]),
        (["touch_columns"], ["status"]),  # already the column of a field
        (["touch_columns"], ["updated_at; DROP"]),
        (["extra_setting"], True),
        (["record_fields", 0, "role"], "guard"),  # no key field left
        (["record_fields", 1, "role"], "key"),  # two key fields
        (["record_fields", 0, "required"], False),
        (["record_fields", 0, "pattern"], None),  # unrestricted text
        (["record_fields", 0, "pattern"], "CB-["),
        (["record_fields", 0, "column"], "case_id; DROP TABLE x"),
        (["record_fields", 1, "name"], "case_id"),
        (["shared_fields", 0, "values"], []),
        (["shared_fields", 0, "role"], "guard"),
        (["transitions", "from_field"], "missing"),
        (["transitions", "allowed"], {"OPEN": ["DELETED"]}),
        (["expected_rows"], "len(case_ids)"),
        (["template"], "../../secrets.sql.j2"),
    ],
)
def test_invalid_definitions_rejected(tmp_path, path, value):
    data = copy.deepcopy(raw_definition())
    set_path(data, path, value)

    with pytest.raises((ValidationError, ValueError)):
        load_category(write(tmp_path, data))


def test_unsafe_yaml_tag_rejected(tmp_path):
    path = tmp_path / "evil.yaml"
    path.write_text("name: !!python/object/apply:os.getcwd []\n", encoding="utf-8")

    with pytest.raises(yaml.YAMLError):
        load_category(path)


def test_name_must_match_file_name(tmp_path):
    path = tmp_path / "something_else.yaml"
    path.write_text(CHARGEBACK_PATH.read_text(encoding="utf-8"), encoding="utf-8")

    with pytest.raises(ValueError, match="must match the file name"):
        load_category(path)


@pytest.mark.parametrize(
    "field, value",
    [("case_id", "CB-104218"), ("amount", "487.35"), ("new_status", "WON")],
)
def test_fields_accept_valid_values(field, value):
    assert load_category(CHARGEBACK_PATH).field(field).accepts(value)


@pytest.mark.parametrize(
    "field, value",
    [
        ("case_id", "CB-10421"),
        ("case_id", "CB-104218\n"),
        ("case_id", "CB-104218' OR '1'='1"),
        ("case_id", "CB-١٠٤٢١٨"),  # non-ASCII digits
        ("case_id", 104218),
        ("amount", "487.3"),
        ("amount", "-487.35"),
        ("amount", "487.35; DROP TABLE ops.chargebacks"),
        ("new_status", "won"),
        ("new_status", "WON'--"),
        ("reason_code", "customer said so"),
    ],
)
def test_fields_reject_bad_values(field, value):
    assert not load_category(CHARGEBACK_PATH).field(field).accepts(value)
