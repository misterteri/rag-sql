import sqlite3

from data.generate_db import TABLES, generate, content_hash, _CJK_STEMS


def _build(tmp_path, seed=None):
    p = tmp_path / "db.sqlite"
    generate(str(p)) if seed is None else generate(str(p), seed=seed)
    return str(p)


def test_all_tables_present_and_populated(tmp_path):
    db = _build(tmp_path)
    con = sqlite3.connect(db)
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(TABLES) <= names
    assert 6 <= len(TABLES) <= 8
    for t in TABLES:
        n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        assert n > 0, f"{t} is empty"


def test_generation_is_deterministic(tmp_path):
    a = content_hash(_build(tmp_path / "a", seed=20260707))
    b = content_hash(_build(tmp_path / "b", seed=20260707))
    assert a == b, "same seed must yield identical content"


def test_different_seed_changes_content(tmp_path):
    a = content_hash(_build(tmp_path / "a", seed=1))
    b = content_hash(_build(tmp_path / "b", seed=2))
    assert a != b


def test_cjk_vendor_names_present_and_intact(tmp_path):
    db = _build(tmp_path)
    con = sqlite3.connect(db)
    names = [r[0] for r in con.execute("SELECT vendor_name FROM vendors")]
    cjk = [n for n in names if any("一" <= ch <= "鿿" for ch in n)]
    assert cjk, "expected at least one CJK vendor name"
    assert any(n.startswith(stem) for stem in _CJK_STEMS for n in cjk), \
        "CJK stem not found intact in any vendor name"


def test_price_drift_over_time(tmp_path):
    db = _build(tmp_path)
    con = sqlite3.connect(db)
    row = con.execute(
        "SELECT item_id FROM price_quotations GROUP BY item_id "
        "HAVING COUNT(*) >= 3 LIMIT 1"
    ).fetchone()
    assert row, "need an item with >=3 quotes"
    prices = [r[0] for r in con.execute(
        "SELECT unit_price FROM price_quotations WHERE item_id=? ORDER BY quote_date", row
    )]
    assert len(set(prices)) > 1, "price should drift over time, not be constant"
