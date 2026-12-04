import zipfile
from datetime import datetime
from io import BytesIO

from app.database import ViopSignal
from app.services.viop_perf import filter_views, signal_view
from app.services.viop_perf_export import build_viop_perf_xlsx

NOW = datetime(2026, 11, 30, 12, 0)


def _sig(sid, at, sym, d, pct, status, one, mx, closed=None, entry=100.0):
    return ViopSignal(
        id=sid, user_id=1, symbol=sym, direction=d, timeframe="15m", bar_key=str(sid),
        signal_at=at, success_pct=pct, entry_price=entry, tp_price=entry * 0.96,
        sl_price=entry * 1.03, current_price=entry, max_change_pct=mx,
        reached_1pct=one, status=status, closed_at=closed, source_label="Alarm A",
    )


def _views():
    rows = [
        _sig(1, datetime(2026, 11, 26, 10, 30), "THYAO1!", "SAT", 90, "open", True, -3.1),
        _sig(2, datetime(2026, 11, 25, 15, 0), "ASELS1!", "SAT", 94, "sl", True, -1.0,
             datetime(2026, 11, 25, 17, 0)),
        _sig(3, datetime(2026, 11, 19, 17, 30), "VAKBN1!", "AL", 86, "sl", False, 0.0,
             datetime(2026, 11, 20, 10, 0)),
        _sig(4, datetime(2026, 11, 12, 12, 0), "AEFES1!", "SAT", None, "tp", True, -4.0,
             datetime(2026, 11, 18, 11, 0)),
        _sig(5, datetime(2026, 11, 30, 9, 45), "GARAN1!", "AL", 70, "open", False, 0.2),
    ]
    return [signal_view(r, NOW) for r in rows]


def _ids(views):
    return [v["id"] for v in views]


def test_no_filters_returns_everything():
    assert _ids(filter_views(_views())) == [1, 2, 3, 4, 5]


def test_date_range_is_inclusive_on_both_ends():
    out = filter_views(_views(), date_from="2026-11-19", date_to="2026-11-25")
    assert _ids(out) == [2, 3]
    assert _ids(filter_views(_views(), date_from="2026-11-30")) == [5]
    assert _ids(filter_views(_views(), date_to="2026-11-12")) == [4]


def test_bad_dates_are_ignored_not_fatal():
    assert _ids(filter_views(_views(), date_from="nonsense")) == [1, 2, 3, 4, 5]


def test_contract_is_contains_and_accepts_several():
    assert _ids(filter_views(_views(), contract="thy")) == [1]
    assert _ids(filter_views(_views(), contract="asels, garan")) == [2, 5]


def test_direction_and_min_success():
    assert _ids(filter_views(_views(), direction="AL")) == [3, 5]
    assert _ids(filter_views(_views(), min_success=90)) == [1, 2]
    # A signal without a Başarı value never passes a minimum.
    assert 4 not in _ids(filter_views(_views(), min_success=0))


def test_one_percent_and_outcome():
    assert _ids(filter_views(_views(), one_pct="yes")) == [1, 2, 4]
    assert _ids(filter_views(_views(), one_pct="no")) == [3, 5]
    assert _ids(filter_views(_views(), outcome="mixed")) == [2]
    assert _ids(filter_views(_views(), outcome="bad")) == [3]
    # "good" is a real TP, not a 1% move on a trade that is still open.
    assert _ids(filter_views(_views(), outcome="good")) == [4]
    assert _ids(filter_views(_views(), outcome="open")) == [1, 5]


def test_filters_combine():
    out = filter_views(_views(), direction="SAT", outcome="open", date_from="2026-11-20")
    assert _ids(out) == [1]


def test_xlsx_has_styled_numeric_cells_and_colours():
    blob = build_viop_perf_xlsx(_views())
    with zipfile.ZipFile(BytesIO(blob)) as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert {"xl/styles.xml", "xl/worksheets/sheet1.xml", "xl/workbook.xml"} <= names
        sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        styles = zf.read("xl/styles.xml").decode("utf-8")
    for title in ("Tarih", "Giriş Fiyatı", "Max Değişim %", "Poz Sonucu", "Alarm"):
        assert title in sheet
    assert "THYAO" in sheet and "ASELS" in sheet
    assert 'autoFilter ref="A1:Q6"' in sheet
    assert "Stop %" in sheet
    assert "Seviye" in sheet
    for rgb in ("FFC6EFCE", "FFF4B183", "FFFFC7CE"):
        assert rgb in styles
    # 26.11.2026 as an Excel date serial, 10:30 as a day fraction.
    assert "<v>46352</v>" in sheet
    assert "<v>0.4375</v>" in sheet
    # Max change is stored as a real percentage (-3.1% -> -0.031).
    assert "<v>-0.031</v>" in sheet


def test_xlsx_empty_list_still_valid():
    blob = build_viop_perf_xlsx([])
    with zipfile.ZipFile(BytesIO(blob)) as zf:
        assert zf.testzip() is None
