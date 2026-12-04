"""Tester timeframes 7m and 10m, plus 3m, for VIOP/BIST and FX backtests."""

import pandas as pd

from app.services import borsapy_client, fx_data
from app.services.batch_data import _resample_ohlcv
from app.services.bar_close import TIMEFRAME_SECONDS, timeframe_seconds
from app.services.bias_optimizer import TESTER_TIMEFRAMES


def test_new_timeframe_lengths():
    assert timeframe_seconds("7m") == 420
    assert timeframe_seconds("10m") == 600
    assert TIMEFRAME_SECONDS["3m"] == 180


def test_tester_accepts_3_7_10_minutes():
    for tf in ("3m", "7m", "10m"):
        assert tf in TESTER_TIMEFRAMES
    assert TESTER_TIMEFRAMES.index("3m") < TESTER_TIMEFRAMES.index("7m") < TESTER_TIMEFRAMES.index("10m")


def test_viop_backtest_sources():
    assert borsapy_client._backtest_attempts("7m", 60) == [("1m", "7min")]
    assert borsapy_client._backtest_attempts("10m", 60) == [("5m", "10min")]
    assert borsapy_client._backtest_attempts("3m", 60) == [("3m", None)]


def test_short_feed_note_names_the_scanned_range_and_the_requested_start():
    from app.services.borsapy_client import coverage_note, scan_range_text

    start = pd.Timestamp("2026-11-02 00:00")
    end = pd.Timestamp("2026-12-04 23:59")
    assert scan_range_text(start, end) == "02.11.2026 → 04.12.2026"
    note = coverage_note("3m", "6mo", 32, start=start, end=end)
    assert note.startswith("Uyarı: 6mo")
    assert "İstenen başlangıç: 04.06.2026." in note
    assert "Taranabilen aralık: 02.11.2026 → 04.12.2026." in note
    # Enough history for the request: no note.
    assert coverage_note("3m", "40d", 39, start=start, end=end) == ""


def test_daily_like_bars_are_rejected_for_an_intraday_request():
    from app.services.bar_close import bar_spacing_matches, median_bar_seconds

    # 130 bars over ~180 days: what a daily feed looks like, not 3m.
    daily = pd.date_range("2026-06-08", periods=130, freq="B")
    assert median_bar_seconds(daily) == 86400.0
    assert bar_spacing_matches(daily, "3m") is False
    assert bar_spacing_matches(daily, "1d") is True

    three_min = pd.date_range("2026-11-20 00:00", periods=2000, freq="3min")
    assert bar_spacing_matches(three_min, "3m") is True
    # A 3m request that got 15m bars is also wrong.
    assert bar_spacing_matches(pd.date_range("2026-11-20", periods=500, freq="15min"), "3m") is False


def test_seven_minute_bars_come_out_on_a_7_minute_grid():
    idx = pd.date_range("2026-10-13 10:00", periods=120, freq="1min")
    frame = pd.DataFrame(
        {"Open": 1.0, "High": 1.1, "Low": 0.9, "Close": 1.0, "Volume": 1.0},
        index=idx,
    )
    out = _resample_ohlcv(frame, "7min", asof=pd.Timestamp("2026-10-13 14:00"))
    assert out is not None and len(out) >= 10
    steps = out.index.to_series().diff().dropna().unique()
    assert list(steps) == [pd.Timedelta(minutes=7)]


def test_fx_backtest_requests_the_right_source_interval():
    calls: list[tuple[str, str]] = []

    def fake_download(symbol, period, interval, *, exchange=None, start=None, end=None):
        calls.append((interval, exchange))
        return None

    original_download = fx_data._download_one
    original_auth = borsapy_client.ensure_tradingview_auth
    import app.services.tv_history as tv_history

    original_deep = tv_history.fetch_tv_ohlcv_deep
    fx_data._download_one = fake_download
    borsapy_client.ensure_tradingview_auth = lambda: None
    tv_history.fetch_tv_ohlcv_deep = lambda *a, **k: None
    try:
        fx_data.fetch_ohlcv_one_fx_backtest("EURUSD", "7m", period="60d")
        seen = []
        for iv, _ in calls:
            if not seen or seen[-1] != iv:
                seen.append(iv)
        assert seen == ["7m", "1m"]
        assert calls[0][1] == fx_data.FX_BACKTEST_EXCHANGE

        calls.clear()
        fx_data.fetch_ohlcv_one_fx_backtest("EURUSD", "10m", period="60d")
        seen = []
        for iv, _ in calls:
            if not seen or seen[-1] != iv:
                seen.append(iv)
        assert seen == ["10m", "5m", "1m"]

        calls.clear()
        fx_data.fetch_ohlcv_one_fx_backtest("EURUSD", "3m", period="60d")
        seen = []
        for iv, _ in calls:
            if not seen or seen[-1] != iv:
                seen.append(iv)
        assert seen == ["3m", "1m"]
    finally:
        fx_data._download_one = original_download
        borsapy_client.ensure_tradingview_auth = original_auth
        tv_history.fetch_tv_ohlcv_deep = original_deep
