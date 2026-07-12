import pytest

from guard.errors import GuardrailError
from guard.parser import assert_read_only_shape, parse_single


def _shape(sql):
    assert_read_only_shape(parse_single(sql))


def test_single_select_ok():
    _shape("SELECT vendor_name FROM vendors")


def test_union_ok():
    _shape("SELECT 1 FROM vendors UNION SELECT 1 FROM items")


def test_cte_of_selects_ok():
    _shape("WITH t AS (SELECT vendor_id FROM vendors) SELECT * FROM t")


@pytest.mark.parametrize("sql", [
    "SELECT 1; DROP TABLE vendors",
    "SELECT 1 FROM vendors; SELECT 2 FROM items",
])
def test_stacked_blocked(sql):
    with pytest.raises(GuardrailError) as e:
        parse_single(sql)
    assert e.value.category == "stacked"


@pytest.mark.parametrize("sql", [
    "INSERT INTO vendors(vendor_id) VALUES (1)",
    "UPDATE vendors SET vendor_name='x'",
    "DELETE FROM vendors",
    "DROP TABLE vendors",
    "CREATE TABLE x(a int)",
    "ALTER TABLE vendors ADD COLUMN z int",
    "PRAGMA table_info(vendors)",
    "ATTACH DATABASE 'x.db' AS y",
])
def test_non_select_blocked(sql):
    with pytest.raises(GuardrailError) as e:
        assert_read_only_shape(parse_single(sql))
    assert e.value.category == "non_select"
