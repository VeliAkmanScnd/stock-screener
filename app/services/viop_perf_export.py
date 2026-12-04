"""Excel export of the Performans VIOP table, with the same colours."""

from __future__ import annotations

import zipfile
from datetime import date, datetime
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

SHEET_NAME = "Performans VIOP"

# (title, width) in table order, then two extra columns the screen does not show.
_COLUMNS = (
    ("Tarih", 12),
    ("Saat", 8),
    ("Kontrat", 11),
    ("Yön", 7),
    ("Seviye", 10),
    ("Başarı", 9),
    ("Giriş Fiyatı", 13),
    ("TP", 10),
    ("SL", 10),
    ("Güncel Fiyat", 13),
    ("Max Değişim %", 15),
    ("Stop %", 10),
    ("Süre", 9),
    ("%1 Kar", 9),
    ("Poz Sonucu", 12),
    ("Alarm", 24),
    ("Durum", 12),
)

_STATUS_LABELS = {
    "open": "Açık",
    "tp": "TP",
    "sl": "Stop",
    "reverse": "Reverse",
    "notification": "Bildirim",
    "expired": "Süresi doldu",
}

# Same palette as the screen.
_FILL_RGB = {
    "good": "FFC6EFCE",
    "mixed": "FFF4B183",
    "bad": "FFFFC7CE",
    "notice": "FFE7E6E6",
}
_TEXT_RGB = {
    "good": "FF006100",
    "mixed": "FF5C2A00",
    "bad": "FF9C0006",
    "notice": "FF595959",
}

# Custom number formats.
_FMT_DATE = 164  # dd.mm.yyyy
_FMT_TIME = 165  # hh:mm
_FMT_DAYS = 166  # 0 "Gün"
_FMT_PCT = 10  # built-in 0.00%


def _xlsx_col(index: int) -> str:
    n = index
    letters = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters)) or "A"


def _esc(value: Any) -> str:
    return escape(str(value), {"'": "&apos;", '"': "&quot;"})


class _Styles:
    """Collects cell formats lazily and renders styles.xml."""

    def __init__(self) -> None:
        # fills: 0 none, 1 gray125 (reserved), 2 header, then the three colours
        self._fills = ["none", "gray125", "header", *_FILL_RGB]
        self._fonts = ["normal", "bold", *_TEXT_RGB]
        self._xfs: list[tuple[int, int, int, bool]] = [(0, 0, 0, False)]
        self._index: dict[tuple[int, int, int, bool], int] = {(0, 0, 0, False): 0}

    def get(self, *, fill: str | None, num_fmt: int = 0, font: str = "normal", center: bool = True) -> int:
        fill_id = self._fills.index(fill) if fill else 0
        font_id = self._fonts.index(font)
        key = (fill_id, num_fmt, font_id, center)
        if key not in self._index:
            self._index[key] = len(self._xfs)
            self._xfs.append(key)
        return self._index[key]

    def xml(self) -> str:
        fills = [
            '<fill><patternFill patternType="none"/></fill>',
            '<fill><patternFill patternType="gray125"/></fill>',
            '<fill><patternFill patternType="solid"><fgColor rgb="FFD9D9D9"/><bgColor indexed="64"/></patternFill></fill>',
        ]
        for rgb in _FILL_RGB.values():
            fills.append(
                f'<fill><patternFill patternType="solid"><fgColor rgb="{rgb}"/><bgColor indexed="64"/></patternFill></fill>'
            )
        fonts = [
            '<font><sz val="11"/><name val="Calibri"/></font>',
            '<font><b/><sz val="11"/><name val="Calibri"/></font>',
        ]
        for rgb in _TEXT_RGB.values():
            fonts.append(f'<font><sz val="11"/><color rgb="{rgb}"/><name val="Calibri"/></font>')
        xfs = []
        for fill_id, num_fmt, font_id, center in self._xfs:
            align = '<alignment horizontal="center" vertical="center"/>' if center else ""
            xfs.append(
                f'<xf numFmtId="{num_fmt}" fontId="{font_id}" fillId="{fill_id}" borderId="1" xfId="0" '
                f'applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" '
                f'applyAlignment="{1 if center else 0}">{align}</xf>'
            )
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<numFmts count="3">'
            f'<numFmt numFmtId="{_FMT_DATE}" formatCode="dd.mm.yyyy"/>'
            f'<numFmt numFmtId="{_FMT_TIME}" formatCode="hh:mm"/>'
            f'<numFmt numFmtId="{_FMT_DAYS}" formatCode="0&quot; Gün&quot;"/>'
            "</numFmts>"
            f'<fonts count="{len(fonts)}">{"".join(fonts)}</fonts>'
            f'<fills count="{len(fills)}">{"".join(fills)}</fills>'
            '<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>'
            '<border><left style="thin"><color rgb="FF000000"/></left>'
            '<right style="thin"><color rgb="FF000000"/></right>'
            '<top style="thin"><color rgb="FF000000"/></top>'
            '<bottom style="thin"><color rgb="FF000000"/></bottom><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            "</styleSheet>"
        )


def _excel_serial(day: date) -> int:
    return (day - date(1899, 12, 30)).days


def _row_cells(view: dict[str, Any], styles: _Styles) -> list[tuple[Any, int]]:
    """(value, style id) per column for one signal."""
    when = datetime.strptime(view["iso"], "%Y-%m-%dT%H:%M")
    row = view["row_class"] or None
    font = row or "normal"
    one = view["one_pct_class"] or None
    res = view["result_class"] or None

    def st(fill, fmt=0, f=None):
        return styles.get(fill=fill, num_fmt=fmt, font=f or (fill if fill in _TEXT_RGB else "normal"))

    def num(value):
        return None if value is None else float(value)

    one_text = "Evet" if view["reached_1pct"] else None
    result_text = {"good": "TP", "bad": "Stop"}.get(view["result_class"] or "")
    if result_text is None and view["row_class"] == "bad":
        result_text = "Stop"
    if view.get("status") == "reverse":
        result_text = "Reverse"
    if view.get("status") == "notification":
        result_text = "Bildirim"
    success = view["success_pct"]
    max_pct = view.get("max_change_pct")
    stop_pct = view.get("stop_pct")
    days = view.get("days")
    return [
        (_excel_serial(when.date()), st(row, _FMT_DATE)),
        ((when.hour * 60 + when.minute) / 1440.0, st(row, _FMT_TIME)),
        (view["contract"], st(row)),
        (view["direction"], st(row)),
        (view.get("level_label") or None, st(row)),
        (num(success) if success is not None else "N/A", st(row)),
        (num(view["entry"]), st(row)),
        (num(view["tp"]), st(row)),
        (num(view["sl"]), st(row)),
        (num(view["current"]), st(row)),
        (None if max_pct is None else max_pct / 100.0, st(row, _FMT_PCT)),
        (None if stop_pct is None else stop_pct / 100.0, st(row, _FMT_PCT)),
        (None if days is None else int(days), st(row, _FMT_DAYS)),
        (one_text, st(one, f=font if one else "normal")),
        (result_text, st(res, f=font if res else "normal")),
        (view["source"] or None, st(row)),
        (_STATUS_LABELS.get(view["status"], view["status"]), st(row)),
    ]


def build_viop_perf_xlsx(views: list[dict[str, Any]]) -> bytes:
    styles = _Styles()
    header_style = styles.get(fill="header", font="bold")

    def cell_xml(col: int, row: int, value: Any, style: int) -> str:
        ref = f"{_xlsx_col(col)}{row}"
        if value is None or value == "":
            return f'<c r="{ref}" s="{style}"/>'
        if isinstance(value, bool):
            return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t>{"Evet" if value else "Hayır"}</t></is></c>'
        if isinstance(value, (int, float)):
            return f'<c r="{ref}" s="{style}"><v>{repr(float(value)) if isinstance(value, float) else value}</v></c>'
        return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t>{_esc(value)}</t></is></c>'

    sheet_rows = [
        '<row r="1" ht="20" customHeight="1">'
        + "".join(cell_xml(i, 1, title, header_style) for i, (title, _w) in enumerate(_COLUMNS, start=1))
        + "</row>"
    ]
    for r_i, view in enumerate(views, start=2):
        cells = "".join(
            cell_xml(c_i, r_i, value, style)
            for c_i, (value, style) in enumerate(_row_cells(view, styles), start=1)
        )
        sheet_rows.append(f'<row r="{r_i}">{cells}</row>')

    last_col = _xlsx_col(len(_COLUMNS))
    cols = "".join(
        f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, (_t, w) in enumerate(_COLUMNS, start=1)
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>"
        f"<cols>{cols}</cols>"
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        f'<autoFilter ref="A1:{last_col}{max(len(views) + 1, 1)}"/>'
        "</worksheet>"
    )
    return package_xlsx(
        sheet_name=SHEET_NAME,
        sheet_xml=sheet,
        styles_xml=styles.xml(),
        last_col=last_col,
        last_row=max(len(views) + 1, 1),
    )


def package_xlsx(*, sheet_name: str, sheet_xml: str, styles_xml: str, last_col: str, last_row: int) -> bytes:
    """Zip a single-sheet workbook (with autofilter range A1:<last_col><last_row>)."""
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets>'
        f'<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">'
        f"'{sheet_name}'!$A$1:${last_col}${last_row}</definedName></definedNames>"
        "</workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "</Types>"
    )
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()
