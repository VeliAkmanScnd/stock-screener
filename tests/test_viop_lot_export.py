"""Alınabilir lot tablosu: hesap + Excel dışa aktarma."""

from __future__ import annotations

import io

from app.services.viop_lot_export import build_lot_xlsx, compute_lot_rows

CONTRACTS = [
    {"ticker": "USDTRY", "name": "USD/TRY", "margin": 8000.0, "price": 50.0, "multiplier": 1000.0,
     "currency": "TL", "group": "doviz"},
    {"ticker": "THYAO", "name": "Türk Hava Yolları", "margin": 4758.0, "price": 327.35, "multiplier": 100.0,
     "currency": "TL", "group": "pay"},
    {"ticker": "XAUUSD", "name": "Altın (USD)", "margin": 500.0, "price": 3700.0, "multiplier": 1.0,
     "currency": "USD", "group": "emtia"},
    {"ticker": "BOZUK", "name": "Fiyatsız", "margin": 0.0, "price": 0.0, "multiplier": 1.0,
     "currency": "TL", "group": "pay"},
]


def test_lots_are_floor_of_amount_over_margin_tl() -> None:
    rows = {r["ticker"]: r for r in compute_lot_rows(CONTRACTS, 100_000)}
    assert "BOZUK" not in rows

    thy = rows["THYAO"]
    assert thy["lots"] == 21  # 100000 / 4758
    assert thy["used"] == 21 * 4758
    assert abs(thy["used"] + thy["remaining"] - 100_000) < 1e-6
    assert abs(thy["notional"] - 21 * 327.35 * 100) < 1e-6
    assert abs(thy["leverage"] - 327.35 * 100 / 4758) < 1e-9

    # USD teminat USDTRY ile TL'ye çevrilir: 500 USD * 50 = 25.000 TL -> 4 lot
    gold = rows["XAUUSD"]
    assert gold["margin_tl"] == 25_000
    assert gold["lots"] == 4
    assert gold["notional"] == 4 * 3700 * 1 * 50
    assert gold["currency"] == "USD"
    assert gold["group"] == "Emtia"


def test_tickers_select_and_order_rows() -> None:
    rows = compute_lot_rows(CONTRACTS, 100_000, ["xauusd", "THYAO", "YOK"])
    assert [r["ticker"] for r in rows] == ["XAUUSD", "THYAO"]


def test_small_amount_gives_zero_lots() -> None:
    rows = {r["ticker"]: r for r in compute_lot_rows(CONTRACTS, 1_000)}
    assert rows["THYAO"]["lots"] == 0
    assert rows["THYAO"]["used"] == 0
    assert rows["THYAO"]["remaining"] == 1_000


def test_excel_roundtrip() -> None:
    import openpyxl

    rows = compute_lot_rows(CONTRACTS, 100_000, ["THYAO", "XAUUSD"])
    wb = openpyxl.load_workbook(io.BytesIO(build_lot_xlsx(rows)))
    ws = wb["Alınabilir Lot"]
    header = [c.value for c in ws[1]]
    assert header[0] == "Kod" and "Alınabilir Lot" in header
    lots_col = header.index("Alınabilir Lot")
    assert ws.max_row == 3
    assert ws.cell(2, 1).value == "THYAO"
    assert ws.cell(2, lots_col + 1).value == 21
    assert ws.cell(3, 1).value == "XAUUSD"
    assert ws.cell(3, lots_col + 1).value == 4
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:L3"
