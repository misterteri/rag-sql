"""Deterministic, seeded synthetic-procurement SQLite database generator.

Rebuilds (as a normalized SQLite schema) the shape of the original production
system's 5 Oracle views (``gm_ai_po_quotation_v``, ``alter_part_mv``,
``future_demand_mv``, ``received_history``, ``part_desc_mv``) into 8 joinable
tables: vendors, items, alternate_parts, price_quotations, purchase_orders,
po_lines, receipt_history, demand_forecast.

Determinism contract
---------------------
The *only* source of entropy anywhere in this module is the ``random.Random``
instance (``rng``) constructed from the caller's ``seed``. No bare ``random``
calls, no ``time.time()``, no ``uuid.uuid4()``, no filesystem/OS entropy of
any kind. That is what lets ``content_hash()`` be identical across two runs
given the same seed, and different given a different seed.

Text encoding: everything is handled as native Python ``str`` and hashed as
utf-8. CJK vendor names are first-class data, never transliterated or
ASCII-sanitized.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import random
import sqlite3

SEED = 20260707

TABLES = (
    "vendors",
    "items",
    "alternate_parts",
    "price_quotations",
    "purchase_orders",
    "po_lines",
    "receipt_history",
    "demand_forecast",
)

_SCHEMA = """
CREATE TABLE vendors (
    vendor_id INTEGER PRIMARY KEY,
    vendor_name TEXT NOT NULL,
    country TEXT NOT NULL,
    currency TEXT NOT NULL
);

CREATE TABLE items (
    item_id INTEGER PRIMARY KEY,
    item_code TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    uom TEXT NOT NULL
);

CREATE TABLE alternate_parts (
    item_id INTEGER NOT NULL REFERENCES items(item_id),
    alt_item_id INTEGER NOT NULL REFERENCES items(item_id)
);

CREATE TABLE price_quotations (
    quote_id INTEGER PRIMARY KEY,
    vendor_id INTEGER NOT NULL REFERENCES vendors(vendor_id),
    item_id INTEGER NOT NULL REFERENCES items(item_id),
    quote_date TEXT NOT NULL,
    unit_price REAL NOT NULL,
    currency TEXT NOT NULL
);

CREATE TABLE purchase_orders (
    po_id INTEGER PRIMARY KEY,
    vendor_id INTEGER NOT NULL REFERENCES vendors(vendor_id),
    order_date TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE po_lines (
    po_line_id INTEGER PRIMARY KEY,
    po_id INTEGER NOT NULL REFERENCES purchase_orders(po_id),
    item_id INTEGER NOT NULL REFERENCES items(item_id),
    qty INTEGER NOT NULL,
    unit_price REAL NOT NULL
);

CREATE TABLE receipt_history (
    receipt_id INTEGER PRIMARY KEY,
    po_line_id INTEGER NOT NULL REFERENCES po_lines(po_line_id),
    received_date TEXT NOT NULL,
    qty_received INTEGER NOT NULL
);

CREATE TABLE demand_forecast (
    forecast_id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(item_id),
    period TEXT NOT NULL,
    forecast_qty INTEGER NOT NULL
);
"""

# ---------------------------------------------------------------------------
# Reference data (static; not entropy -- these are just vocabularies that
# `rng` selects from).
# ---------------------------------------------------------------------------

_CJK_STEMS = [
    "台灣嘉碩科技股份有限公司",
    "鴻海精密工業",
    "台積電子材料",
    "深圳華強電子",
    "京都精機",
    "上海精密緊固件",
    "三星電子零組件",
    "廣州順德五金",
    "東京電子工業",
    "現代精工株式會社",
    "蘇州華陽精密",
    "大阪金屬工業",
]
_CJK_COUNTRIES = [
    ("Taiwan", "TWD"),
    ("China", "CNY"),
    ("Japan", "JPY"),
    ("South Korea", "KRW"),
]

_EN_STEMS = [
    "Meridian Components",
    "Aperture Supply",
    "Northwind Fasteners",
    "Vertex Alloys",
    "Ironclad Industrial",
    "Summit Precision",
    "Blue Ridge Metals",
    "Harborline Machine Works",
    "Cascade Electronics",
    "Redstone Manufacturing",
    "Pinnacle Hardware",
    "Anchor Point Supply",
]
_EN_COUNTRIES = [
    ("USA", "USD"),
    ("Germany", "EUR"),
    ("Vietnam", "VND"),
    ("Malaysia", "MYR"),
    ("Singapore", "SGD"),
]

_CATEGORIES = [
    "Fasteners",
    "Electronic Components",
    "Raw Materials",
    "Packaging",
    "Machined Parts",
    "Connectors",
    "Adhesives",
    "Semiconductors",
]
_ADJECTIVES = [
    "Precision",
    "Standard",
    "Heavy-Duty",
    "Miniature",
    "High-Temp",
    "Low-Profile",
    "Reinforced",
    "Industrial-Grade",
]
_NOUNS = [
    "Bracket",
    "Washer",
    "Gasket",
    "Connector Housing",
    "Sensor Module",
    "Relay",
    "Capacitor",
    "Resistor Array",
    "Bearing",
    "Shaft",
    "Valve",
    "Spring",
    "Terminal Block",
    "Enclosure",
    "Harness Clip",
]
_ITEM_CODE_SUFFIXES = "RSXABCD"
_UOMS = ["EA", "BOX", "KG", "M", "SET", "ROLL"]
_PO_STATUSES = ["OPEN", "CLOSED", "PARTIAL", "CANCELLED"]

# Row-count targets (tuned to land around ~110-150k total rows / <50MB).
N_VENDORS = 180
N_ITEMS = 3000
ALT_PART_RATE = 0.20
N_PURCHASE_ORDERS = 6000

_BASE_DATE = datetime.date(2023, 1, 1)


def _add_months(base: datetime.date, months: int) -> datetime.date:
    total = base.month - 1 + months
    year = base.year + total // 12
    month = total % 12 + 1
    day = min(base.day, 28)
    return datetime.date(year, month, day)


def _iso(d: datetime.date) -> str:
    return d.isoformat()


def _make_vendors(rng: random.Random) -> list[tuple[int, str, str, str]]:
    rows = []
    for i in range(1, N_VENDORS + 1):
        if rng.random() < 0.5:
            stem = rng.choice(_CJK_STEMS)
            country, currency = rng.choice(_CJK_COUNTRIES)
        else:
            stem = rng.choice(_EN_STEMS)
            country, currency = rng.choice(_EN_COUNTRIES)
        name = f"{stem} #{i:03d}"
        rows.append((i, name, country, currency))
    return rows


def _make_items(rng: random.Random) -> list[tuple[int, str, str, str, str]]:
    rows = []
    for i in range(1, N_ITEMS + 1):
        category = rng.choice(_CATEGORIES)
        code = (
            f"{rng.randint(100, 999)}-{rng.randint(100, 999)}-"
            f"{rng.randint(1000, 9999)}{rng.choice(_ITEM_CODE_SUFFIXES)}"
        )
        description = f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)}"
        uom = rng.choice(_UOMS)
        rows.append((i, code, description, category, uom))
    return rows


def _make_alternate_parts(rng: random.Random, item_ids: list[int]) -> list[tuple[int, int]]:
    rows = []
    for item_id in item_ids:
        if rng.random() < ALT_PART_RATE:
            alt = rng.choice(item_ids)
            while alt == item_id:
                alt = rng.choice(item_ids)
            rows.append((item_id, alt))
    return rows


def _make_price_quotations(
    rng: random.Random,
    item_ids: list[int],
    vendor_ids: list[int],
    vendor_currency: dict[int, str],
) -> tuple[list[tuple[int, int, int, str, float, str]], dict[int, float]]:
    rows: list[tuple[int, int, int, str, float, str]] = []
    item_base_price: dict[int, float] = {}
    quote_id = 1
    for item_id in item_ids:
        base_price = round(rng.uniform(1.0, 500.0), 2)
        item_base_price[item_id] = base_price
        num_vendors_for_item = rng.randint(1, 3)
        chosen_vendors = rng.sample(vendor_ids, k=num_vendors_for_item)
        for vendor_id in chosen_vendors:
            price = base_price * rng.uniform(0.85, 1.15)
            num_quotes = rng.randint(3, 8)
            start_offset = rng.randint(0, 6)
            start_date = _add_months(_BASE_DATE, start_offset)
            for q in range(num_quotes):
                if q > 0:
                    price *= 1 + rng.uniform(-0.04, 0.06)
                quote_date = _add_months(start_date, q)
                rows.append((
                    quote_id,
                    vendor_id,
                    item_id,
                    _iso(quote_date),
                    round(price, 4),
                    vendor_currency[vendor_id],
                ))
                quote_id += 1
    return rows, item_base_price


def _make_purchase_orders_and_lines(
    rng: random.Random,
    vendor_ids: list[int],
    item_ids: list[int],
    item_base_price: dict[int, float],
) -> tuple[
    list[tuple[int, int, str, str]],
    list[tuple[int, int, int, int, float]],
]:
    po_rows = []
    line_rows = []
    po_line_id = 1
    for po_id in range(1, N_PURCHASE_ORDERS + 1):
        vendor_id = rng.choice(vendor_ids)
        order_date = _add_months(_BASE_DATE, rng.randint(0, 24))
        order_date = order_date + datetime.timedelta(days=rng.randint(0, 27))
        status = rng.choice(_PO_STATUSES)
        po_rows.append((po_id, vendor_id, _iso(order_date), status))

        num_lines = rng.randint(1, 5)
        for _ in range(num_lines):
            item_id = rng.choice(item_ids)
            qty = rng.randint(1, 500)
            unit_price = round(item_base_price[item_id] * rng.uniform(0.9, 1.1), 4)
            line_rows.append((po_line_id, po_id, item_id, qty, unit_price))
            po_line_id += 1
    return po_rows, line_rows


def _make_receipt_history(
    rng: random.Random,
    po_lines: list[tuple[int, int, int, int, float]],
    po_order_date: dict[int, datetime.date],
) -> list[tuple[int, int, str, int]]:
    rows = []
    receipt_id = 1
    for po_line_id, po_id, _item_id, qty, _unit_price in po_lines:
        num_receipts = rng.randint(0, 2)
        order_date = po_order_date[po_id]
        for _ in range(num_receipts):
            received_date = order_date + datetime.timedelta(days=rng.randint(5, 60))
            qty_received = rng.randint(1, qty)
            rows.append((receipt_id, po_line_id, _iso(received_date), qty_received))
            receipt_id += 1
    return rows


def _make_demand_forecast(
    rng: random.Random, item_ids: list[int]
) -> list[tuple[int, int, str, int]]:
    rows = []
    forecast_id = 1
    for item_id in item_ids:
        num_periods = rng.randint(6, 12)
        for p in range(num_periods):
            period_date = _add_months(_BASE_DATE, p)
            period = f"{period_date.year:04d}-{period_date.month:02d}"
            forecast_qty = rng.randint(10, 1000)
            rows.append((forecast_id, item_id, period, forecast_qty))
            forecast_id += 1
    return rows


def generate(db_path: str, *, seed: int = SEED) -> None:
    """Build a fresh SQLite file at ``db_path`` (dropping any existing file).

    All row content is derived solely from ``random.Random(seed)`` -- no
    other entropy source is consulted anywhere in this call graph.
    """
    if os.path.exists(db_path):
        os.remove(db_path)
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    rng = random.Random(seed)

    con = sqlite3.connect(db_path)
    try:
        con.executescript(_SCHEMA)

        vendor_rows = _make_vendors(rng)
        vendor_ids = [r[0] for r in vendor_rows]
        vendor_currency = {r[0]: r[3] for r in vendor_rows}
        con.executemany("INSERT INTO vendors VALUES (?, ?, ?, ?)", vendor_rows)

        item_rows = _make_items(rng)
        item_ids = [r[0] for r in item_rows]
        con.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?)", item_rows)

        alt_rows = _make_alternate_parts(rng, item_ids)
        con.executemany("INSERT INTO alternate_parts VALUES (?, ?)", alt_rows)

        quote_rows, item_base_price = _make_price_quotations(
            rng, item_ids, vendor_ids, vendor_currency
        )
        con.executemany(
            "INSERT INTO price_quotations VALUES (?, ?, ?, ?, ?, ?)", quote_rows
        )

        po_rows, line_rows = _make_purchase_orders_and_lines(
            rng, vendor_ids, item_ids, item_base_price
        )
        con.executemany("INSERT INTO purchase_orders VALUES (?, ?, ?, ?)", po_rows)
        con.executemany("INSERT INTO po_lines VALUES (?, ?, ?, ?, ?)", line_rows)

        po_order_date = {
            po_id: datetime.date.fromisoformat(order_date)
            for po_id, _vendor_id, order_date, _status in po_rows
        }
        receipt_rows = _make_receipt_history(rng, line_rows, po_order_date)
        con.executemany(
            "INSERT INTO receipt_history VALUES (?, ?, ?, ?)", receipt_rows
        )

        forecast_rows = _make_demand_forecast(rng, item_ids)
        con.executemany(
            "INSERT INTO demand_forecast VALUES (?, ?, ?, ?)", forecast_rows
        )

        con.commit()
    finally:
        con.close()


def content_hash(db_path: str) -> str:
    """SHA-256 over all tables' rows in a canonical (sorted) order.

    Used to assert determinism: same seed -> same hash, different seed ->
    different hash. Hashing is over the logical row content (utf-8 encoded),
    not the raw SQLite file bytes, since those can vary run-to-run even for
    identical logical content.
    """
    con = sqlite3.connect(db_path)
    try:
        h = hashlib.sha256()
        for t in sorted(TABLES):
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
            order = ", ".join(cols)
            for row in con.execute(f"SELECT * FROM {t} ORDER BY {order}"):
                h.update(repr(row).encode("utf-8"))
        return h.hexdigest()
    finally:
        con.close()


if __name__ == "__main__":
    import sys

    out = sys.argv[1] if len(sys.argv) > 1 else "data/db.sqlite"
    generate(out)
    print(f"wrote {out}")
