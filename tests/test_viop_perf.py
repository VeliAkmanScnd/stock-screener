import tempfile
from datetime import datetime
from pathlib import Path

import pandas as pd

from app.services import viop_perf
from app.services.viop_perf import (
    evaluate_signal,
    filter_views,
    in_check_window,
    level_mode_from_config,
    row_outcome,
    signal_view,
    summarize,
)

SIGNAL_AT = datetime(2026, 11, 25, 12, 0)
NOW = datetime(2026, 11, 25, 16, 0)


def _frame(rows: list[tuple[str, float, float, float]]) -> pd.DataFrame:
    """rows: (bar open 'HH:MM', high, low, close) on 25.11.2026, 15m bars."""
    idx = pd.DatetimeIndex([pd.Timestamp(f"2026-11-25 {t}") for t, *_ in rows])
    return pd.DataFrame(
        {
            "Open": [r[3] for r in rows],
            "High": [r[1] for r in rows],
            "Low": [r[2] for r in rows],
            "Close": [r[3] for r in rows],
        },
        index=idx,
    )


def _sell(frame):
    return evaluate_signal(
        direction="SAT", entry=100.0, tp=96.0, sl=103.0,
        signal_at=SIGNAL_AT, frame=frame, now=NOW,
    )


def _buy(frame):
    return evaluate_signal(
        direction="AL", entry=100.0, tp=104.0, sl=97.0,
        signal_at=SIGNAL_AT, frame=frame, now=NOW,
    )


def test_sell_take_profit_is_green():
    out = _sell(_frame([("12:00", 100.2, 99.5, 99.6), ("12:15", 99.8, 95.9, 96.0)]))
    assert out["status"] == "tp"
    assert out["reached_1pct"] is True
    assert out["max_change_pct"] == -4.1
    assert out["closed_at"] == datetime(2026, 11, 25, 12, 30)


def test_sell_one_percent_then_stop_is_orange():
    out = _sell(_frame([("12:00", 100.1, 98.9, 99.0), ("12:15", 103.5, 99.0, 103.2)]))
    assert out["status"] == "sl"
    assert out["reached_1pct"] is True
    assert out["max_change_pct"] == -1.1
    assert row_outcome(out["status"], out["reached_1pct"])["row"] == "mixed"


def test_sell_stopped_without_one_percent_is_red():
    out = _sell(_frame([("12:00", 100.4, 99.6, 100.0), ("12:15", 103.2, 100.0, 103.0)]))
    assert out["status"] == "sl"
    assert out["reached_1pct"] is False
    assert out["max_change_pct"] == -0.4
    assert row_outcome(out["status"], out["reached_1pct"])["row"] == "bad"


def test_bar_touching_stop_does_not_credit_its_own_favorable_move():
    # Same bar hits the stop and a 2% drop: order unknown, so stop counts first.
    out = _sell(_frame([("12:00", 103.5, 98.0, 100.0)]))
    assert out["status"] == "sl"
    assert out["reached_1pct"] is False
    assert out["max_change_pct"] == 0.0


def test_open_signal_tracks_best_move_and_current_price():
    out = _sell(_frame([("12:00", 100.3, 98.7, 99.0), ("12:15", 99.5, 98.2, 98.5)]))
    assert out["status"] == "open"
    assert out["closed_at"] is None
    assert out["reached_1pct"] is True
    assert out["max_change_pct"] == -1.8
    assert out["current_price"] == 98.5


def test_buy_direction_is_positive():
    out = _buy(_frame([("12:00", 101.5, 99.9, 101.0), ("12:15", 104.2, 101.0, 104.0)]))
    assert out["status"] == "tp"
    assert out["max_change_pct"] == 4.2
    assert out["reached_1pct"] is True


def test_buy_never_in_profit_has_zero_max_change():
    out = _buy(_frame([("12:00", 100.0, 99.0, 99.2), ("12:15", 99.8, 98.0, 98.5)]))
    assert out["status"] == "open"
    assert out["max_change_pct"] == 0.0
    assert out["reached_1pct"] is False


def test_bars_before_signal_are_ignored():
    out = _sell(_frame([("11:45", 110.0, 90.0, 100.0), ("12:00", 100.2, 99.8, 100.0)]))
    assert out["status"] == "open"
    assert out["max_change_pct"] == -0.2


def test_no_bars_returns_none_or_open():
    assert _sell(None) is None
    out = _sell(_frame([("11:00", 101.0, 99.0, 100.0)]))
    assert out["status"] == "open"
    assert out["max_change_pct"] == 0.0


def test_check_window_is_weekday_0900_to_1900():
    assert in_check_window(datetime(2026, 11, 26, 9, 0))  # Thursday
    assert in_check_window(datetime(2026, 11, 26, 19, 0))
    assert not in_check_window(datetime(2026, 11, 26, 8, 59))
    assert not in_check_window(datetime(2026, 11, 26, 19, 30))
    assert not in_check_window(datetime(2026, 11, 28, 12, 0))  # Saturday
    assert not in_check_window(datetime(2026, 11, 29, 12, 0))  # Sunday


def test_update_skips_outside_window_without_touching_anything():
    out = viop_perf.update_open_signals(now=datetime(2026, 11, 26, 20, 0))
    assert out == {"skipped": "window", "checked": 0}


def test_level_mode_reads_the_alarm_exit_setting():
    assert level_mode_from_config({"pine_input_overrides": {"exitMode": "Swing RR"}}) == "swing"
    assert level_mode_from_config({"pine_input_overrides": {"exitMode": "Percent"}}) == "pct"
    assert level_mode_from_config({"pine_input_overrides": {}}) == ""
    assert level_mode_from_config(None) == ""


def test_success_rate_is_tp_over_closed_and_follows_the_filter():
    views = [
        {"status": "tp", "row_class": "good", "level_mode": "swing", "contract": "PETKM",
         "direction": "AL", "iso": "2026-11-30T10:00", "success_pct": 80, "reached_1pct": True},
        {"status": "sl", "row_class": "bad", "level_mode": "swing", "contract": "KRDMD",
         "direction": "AL", "iso": "2026-11-30T16:30", "success_pct": 80, "reached_1pct": False},
        {"status": "open", "row_class": "", "level_mode": "pct", "contract": "AEFES",
         "direction": "AL", "iso": "2026-12-01T12:30", "success_pct": 70, "reached_1pct": False},
        {"status": "tp", "row_class": "good", "level_mode": "pct", "contract": "DOAS",
         "direction": "AL", "iso": "2026-12-01T14:00", "success_pct": 90, "reached_1pct": True},
    ]
    all_rows = summarize(views)
    assert all_rows["total"] == 4
    assert all_rows["wins"] == 2 and all_rows["decided"] == 3
    assert all_rows["success_rate"] == round(2 / 3 * 100, 1)
    # The open signal is not a win and not a loss.
    swing = summarize(filter_views(views, level="swing"))
    assert swing["total"] == 2 and swing["wins"] == 1 and swing["decided"] == 2
    assert swing["success_rate"] == 50.0
    assert summarize([views[2]])["success_rate"] is None


def test_open_position_blocks_the_other_side_unless_reverse_is_on():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base, ViopSignal

    with tempfile.TemporaryDirectory() as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.db'}")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        original = viop_perf.SessionLocal
        viop_perf.SessionLocal = Session
        try:
            db = Session()
            db.add(
                ViopSignal(
                    user_id=1, scheduled_scan_id=1, source_label="a", symbol="YKBNK1!",
                    direction="AL", timeframe="15m", bar_key="k", signal_at=SIGNAL_AT,
                    entry_price=34.0, tp_price=35.0, sl_price=33.0, status="open",
                )
            )
            db.commit()
            db.close()

            assert viop_perf.reverse_exit_enabled({}) is True
            assert viop_perf.reverse_exit_enabled(
                {"pine_input_overrides": {"reverse_exit": False}}
            ) is False
            assert viop_perf.viop_signal_conflict("F_YKBNK1226", "AL", reverse_exit=False) == "same"
            assert viop_perf.viop_signal_conflict("YKBNK", "SAT", reverse_exit=False) == "blocked"
            assert viop_perf.viop_signal_conflict("YKBNK", "SAT", reverse_exit=True) == "flip"
            # Nothing is closed until the signal has actually gone out.
            db = Session()
            assert db.query(ViopSignal).one().status == "open"
            db.close()

            assert viop_perf.close_open_as_reverse("YKBNK1!") == 1
            db = Session()
            row = db.query(ViopSignal).one()
            assert row.status == "reverse" and row.closed_at is not None
            db.close()
            assert viop_perf.viop_signal_conflict("YKBNK", "SAT", reverse_exit=False) == "ok"
        finally:
            viop_perf.SessionLocal = original
            engine.dispose()


def test_stop_pct_shows_only_the_loss_and_notices_skip_the_rate():
    from app.database import ViopSignal

    assert viop_perf.stop_loss_pct("AL", 100, 97) == -3.0
    assert viop_perf.stop_loss_pct("SAT", 100, 103) == -3.0
    assert viop_perf.stop_loss_pct("AL", 0, 1) is None
    summary = summarize(
        [
            {"status": "tp", "row_class": "good"},
            {"status": "sl", "row_class": "bad"},
            {"status": "notification", "row_class": ""},
            {"status": "open", "row_class": ""},
        ]
    )
    assert summary["notices"] == 1 and summary["signals"] == 3
    assert summary["decided"] == 2 and summary["success_rate"] == 50.0

    stopped = ViopSignal(
        user_id=1, symbol="SASA1!", direction="SAT", signal_at=SIGNAL_AT,
        entry_price=1.45, tp_price=1.38, sl_price=1.52, status="sl", reached_1pct=False,
    )
    view = signal_view(stopped, now=SIGNAL_AT)
    assert view["stop_pct"] == viop_perf.stop_loss_pct("SAT", 1.45, 1.52)
    stopped.status = "tp"
    assert signal_view(stopped, now=SIGNAL_AT)["stop_pct"] is None
    stopped.status = "notification"
    notice = signal_view(stopped, now=SIGNAL_AT)
    assert notice["max_change_pct"] is None and notice["days"] is None
    assert notice["reached_1pct"] is False and notice["row_class"] == "notice"


def test_stacked_signal_is_reclassified_as_a_notification():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base, ScheduledScan, ViopSignal

    with tempfile.TemporaryDirectory() as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.db'}")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        db = Session()
        try:
            db.add(
                ScheduledScan(
                    id=9,
                    user_id=1,
                    name="kapali",
                    config_json='{"pine_input_overrides": {"reverse_exit": false}}',
                )
            )
            first = ViopSignal(
                user_id=1, symbol="SASA1!", direction="SAT", signal_at=datetime(2026, 12, 2, 12, 30),
                entry_price=1.48, tp_price=1.41, sl_price=1.52, status="tp",
                closed_at=datetime(2026, 12, 2, 16, 0), reached_1pct=True,
            )
            second = ViopSignal(
                user_id=1, symbol="SASA1!", direction="SAT", signal_at=datetime(2026, 12, 2, 13, 0),
                entry_price=1.45, tp_price=1.38, sl_price=1.52, status="tp",
                closed_at=datetime(2026, 12, 2, 16, 30), reached_1pct=True, max_change_pct=-4.8,
            )
            after = ViopSignal(
                user_id=1, symbol="SASA1!", direction="SAT", signal_at=datetime(2026, 12, 2, 17, 0),
                entry_price=1.40, tp_price=1.33, sl_price=1.47, status="open",
            )
            kept = ViopSignal(
                user_id=1, symbol="YKBNK1!", direction="SAT", signal_at=datetime(2026, 12, 3, 18, 0),
                entry_price=33.7, tp_price=33.0, sl_price=34.9, status="tp",
                closed_at=datetime(2026, 12, 4, 11, 0),
            )
            db.add(
                ViopSignal(
                    user_id=1, symbol="YKBNK1!", direction="AL", signal_at=datetime(2026, 12, 3, 11, 15),
                    entry_price=34.2, tp_price=34.9, sl_price=33.0, status="sl",
                    closed_at=datetime(2026, 12, 4, 12, 0),
                )
            )
            blocked = ViopSignal(
                user_id=1, scheduled_scan_id=9, symbol="AKSEN1!", direction="SAT",
                signal_at=datetime(2026, 12, 3, 16, 0),
                entry_price=62.0, tp_price=60.0, sl_price=64.0, status="open",
            )
            db.add_all([first, second, after, kept, blocked])
            db.add(
                ViopSignal(
                    user_id=1, scheduled_scan_id=9, symbol="AKSEN1!", direction="AL",
                    signal_at=datetime(2026, 12, 3, 11, 0),
                    entry_price=61.0, tp_price=63.0, sl_price=59.0, status="open",
                    closed_at=datetime(2026, 12, 4, 10, 0),
                )
            )
            db.commit()

            assert viop_perf.reclassify_stacked_signals(db) == 2
            db.expire_all()
            assert db.get(ViopSignal, second.id).status == "notification"
            assert db.get(ViopSignal, second.id).reached_1pct is False
            assert db.get(ViopSignal, first.id).status == "tp"
            assert db.get(ViopSignal, after.id).status == "open"
            assert db.get(ViopSignal, kept.id).status == "tp"
            assert db.get(ViopSignal, blocked.id).status == "notification"
            assert viop_perf.reclassify_stacked_signals(db) == 0
        finally:
            db.close()
            engine.dispose()


def test_notice_card_is_not_a_trade_card():
    from app.services.telegram_service import format_viop_notice_card

    text = format_viop_notice_card("F_SASA1226", 1.45, "SAT", reason="same", timeframe="15m")
    assert text.startswith("Bildirim")
    assert "pozisyon açmaz" in text
    assert "Kar AL" not in text and "Stop" not in text


def test_row_outcome_colours():
    assert row_outcome("tp", True) == {"row": "good", "one_pct": "good", "result": "good"}
    # A 1% move while the trade is still open colours only the %1 cell.
    assert row_outcome("open", True) == {"row": "", "one_pct": "good", "result": ""}
    assert row_outcome("sl", True) == {"row": "mixed", "one_pct": "good", "result": "bad"}
    assert row_outcome("sl", False) == {"row": "bad", "one_pct": "", "result": "bad"}
    assert row_outcome("open", False) == {"row": "", "one_pct": "", "result": ""}
    # TP closer than 1% still marks the row, without a 1% cell.
    assert row_outcome("tp", False)["row"] == "good"
    assert row_outcome("tp", False)["one_pct"] == ""


def test_record_and_view_round_trip_with_dedupe():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base

    with tempfile.TemporaryDirectory() as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.db'}")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        original = viop_perf.SessionLocal
        viop_perf.SessionLocal = Session
        try:
            row = {
                "symbol": "TRALT1!",
                "price": 38.29,
                "signals": {
                    "market_bias_sell": True,
                    "market_bias_side": "sell",
                    "fib_entry": 38.29,
                    "fib_target": 37.32,
                    "fib_stop": 39.17,
                    "bar_time": "2026-11-16T10:15:00+03:00",
                },
            }
            kwargs = dict(
                scheduled_scan_id=5,
                user_id=1,
                source_label="TRALT Bias",
                timeframe="15m",
                universe="custom",
                custom_source_universe="viop",
                results=[row],
                success_pct=83,
                level_mode="Swing RR",
            )
            assert viop_perf.record_viop_signals(**kwargs) == 1
            # Same bar again (catch-up / repeat send) must not add a second row.
            assert viop_perf.record_viop_signals(**kwargs) == 0
            # Not a VIOP scan: ignored.
            assert (
                viop_perf.record_viop_signals(
                    **{**kwargs, "universe": "bist", "custom_source_universe": None,
                       "results": [{**row, "symbol": "THYAO"}]}
                )
                == 0
            )
            from app.database import ViopSignal

            db = Session()
            try:
                sig = db.query(ViopSignal).one()
                view = signal_view(sig, now=datetime(2026, 11, 16, 15, 0))
            finally:
                db.close()
        finally:
            viop_perf.SessionLocal = original
            engine.dispose()
    assert sig.signal_at == datetime(2026, 11, 16, 10, 30)
    assert sig.level_mode == "swing"
    assert view["level_label"] == "Swing"
    assert view["contract"] == "TRALT"
    assert view["direction"] == "SAT"
    assert (view["date"], view["time"]) == ("16.11.2026", "10:30")
    assert (view["entry"], view["tp"], view["sl"]) == (38.29, 37.32, 39.17)
    assert view["success_pct"] == 83
    assert view["days"] == 1
    assert view["current"] == 38.29  # open: current price shown
    assert view["row_class"] == ""
