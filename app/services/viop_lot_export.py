"""VIOP calculator "N TL ile alınabilir lot" table: row maths + Excel export."""

from __future__ import annotations

import math
from typing import Any

from app.services.viop_perf_export import _esc, _Styles, _xlsx_col, package_xlsx

SHEET_NAME = "Alınabilir Lot"
DEFAULT_AMOUNT = 100_000.0
MAX_AMOUNT = 1_000_000_000_000.0

GROUP_LABELS = {"pay": "Pay", "endeks": "Endeks", "doviz": "Döviz", "emtia": "Emtia"}

_FMT_INT = 3  # built-in #,##0
_FMT_2DP = 4  # built-in #,##0.00

# (title, width, kind)
_COLUMNS = (
    ("Kod", 11, "text"),
    ("Dayanak Varlık", 24, "text"),
    ("Grup", 9, "text"),
    ("Fiyat", 12, "price"),
    ("Teminat / Lot (TL)", 18, "int"),
    ("Kaldıraç (x)", 13, "price"),
    ("Alınabilir Lot", 15, "lots"),
    ("Kullanılan Teminat (TL)", 23, "int"),
    ("Kalan (TL)", 13, "int"),
    ("Sözleşme Değeri (TL)", 21, "int"),
    ("Teminat Para Birimi", 19, "text"),
    ("Teminat / Lot (Sözleşme)", 24, "price"),
)


def _usdtry(contracts: list[dict[str, Any]]) -> float:
    for row in contracts:
        if str(row.get("ticker")).upper() == "USDTRY" and float(row.get("price") or 0) > 0:
            return float(row["price"])
    return 0.0


def compute_lot_rows(
    contracts: list[dict[str, Any]],
    amount: float,
    tickers: list[str] | None = None,
) -> list[dict[str, Any]]:
    """
    Same maths as the calculator screen: lots = floor(amount / margin per lot in TL).

    ``tickers`` selects (and orders) the rows; without it every contract is returned.
    """
    fx = _usdtry(contracts)
    by_ticker = {str(c.get("ticker") or "").upper(): c for c in contracts}
    if tickers:
        picked = [by_ticker[t] for t in (x.strip().upper() for x in tickers) if t in by_ticker]
    else:
        picked = list(contracts)

    rows: list[dict[str, Any]] = []
    for c in picked:
        price = float(c.get("price") or 0)
        margin = float(c.get("margin") or 0)
        multiplier = float(c.get("multiplier") or 0)
        usd = str(c.get("currency") or "TL") == "USD"
        if not (price > 0 and margin > 0 and multiplier > 0):
            continue
        if usd and not fx > 0:
            continue
        margin_tl = margin * fx if usd else margin
        lots = int(math.floor(amount / margin_tl + 1e-9))
        used = lots * margin_tl
        notional = lots * price * multiplier * (fx if usd else 1.0)
        rows.append(
            {
                "ticker": str(c["ticker"]).upper(),
                "name": str(c.get("name") or c["ticker"]),
                "group": GROUP_LABELS.get(str(c.get("group") or "pay"), str(c.get("group") or "")),
                "price": price,
                "margin_tl": margin_tl,
                "leverage": (price * multiplier) / margin,
                "lots": lots,
                "used": used,
                "remaining": max(0.0, amount - used),
                "notional": notional,
                "currency": "USD" if usd else "TL",
                "margin_native": margin,
            }
        )
    return rows


def build_lot_xlsx(rows: list[dict[str, Any]]) -> bytes:
    styles = _Styles()
    header_style = styles.get(fill="header", font="bold")
    text_style = styles.get(fill=None, center=False)
    fmts = {
        "text": text_style,
        "int": styles.get(fill=None, num_fmt=_FMT_INT, center=False),
        "price": styles.get(fill=None, num_fmt=_FMT_2DP, center=False),
        "lots": styles.get(fill=None, num_fmt=_FMT_INT, font="bold", center=False),
    }

    def cell(col: int, row: int, value: Any, style: int) -> str:
        ref = f"{_xlsx_col(col)}{row}"
        if value is None or value == "":
            return f'<c r="{ref}" s="{style}"/>'
        if isinstance(value, (int, float)):
            return f'<c r="{ref}" s="{style}"><v>{repr(float(value)) if isinstance(value, float) else value}</v></c>'
        return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t>{_esc(value)}</t></is></c>'

    sheet_rows = [
        '<row r="1" ht="20" customHeight="1">'
        + "".join(cell(i, 1, title, header_style) for i, (title, _w, _k) in enumerate(_COLUMNS, start=1))
        + "</row>"
    ]
    for r_i, r in enumerate(rows, start=2):
        values = (
            r["ticker"],
            r["name"],
            r["group"],
            r["price"],
            round(r["margin_tl"], 2),
            round(r["leverage"], 2),
            r["lots"],
            round(r["used"], 2),
            round(r["remaining"], 2),
            round(r["notional"], 2),
            r["currency"],
            r["margin_native"],
        )
        cells = "".join(
            cell(c_i, r_i, v, fmts[_COLUMNS[c_i - 1][2]]) for c_i, v in enumerate(values, start=1)
        )
        sheet_rows.append(f'<row r="{r_i}">{cells}</row>')

    last_col = _xlsx_col(len(_COLUMNS))
    last_row = max(len(rows) + 1, 1)
    cols = "".join(
        f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
        for i, (_t, w, _k) in enumerate(_COLUMNS, start=1)
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>"
        f"<cols>{cols}</cols>"
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        f'<autoFilter ref="A1:{last_col}{last_row}"/>'
        "</worksheet>"
    )
    return package_xlsx(
        sheet_name=SHEET_NAME,
        sheet_xml=sheet,
        styles_xml=styles.xml(),
        last_col=last_col,
        last_row=last_row,
    )
