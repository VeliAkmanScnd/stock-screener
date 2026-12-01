"""Performans VIOP: only moves after the signal was sent count (VESTL 12:46 case)."""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from app.services import viop_perf
from app.services.viop_perf import evaluate_signal, first_tracked_bar, sent_time

DAY = "2026-12-01"
SIGNAL_AT = datetime(2026, 12, 1, 12, 30)  # signal bar (12:15-12:30) close
NOW = datetime(2026, 12, 1, 14, 30)


def _vestl_frame() -> pd.DataFrame:
    """Real VESTL1! 15m bars (index = bar open)."""
    rows = [
        ("12:15", 12.78, 12.87, 12.75, 12.82),  # signal bar, close = Fiyat/Giriş
        ("12:30", 12.82, 12.95, 12.82, 12.84),  # +1.01% BEFORE the 12:46 card
        ("12:45", 12.83, 12.90, 12.82, 12.86),
        ("13:00", 12.87, 12.91, 12.84, 12.85),
        ("13:15", 12.85, 12.89, 12.76, 12.79),
    ]
    idx = pd.DatetimeIndex([pd.Timestamp(f"{DAY} {r[0]}") for r in rows])
    return pd.DataFrame(
        {
            "Open": [r[1] for r in rows],
            "High": [r[2] for r in rows],
            "Low": [r[3] for r in rows],
            "Close": [r[4] for r in rows],
        },
        index=idx,
    )


def _eval(sent_at):
    return evaluate_signal(
        direction="AL", entry=12.82, tp=13.08, sl=12.37,
        signal_at=SIGNAL_AT, sent_at=sent_at, frame=_vestl_frame(), now=NOW,
    )


def test_late_card_does_not_credit_move_before_it_was_sent():
    out = _eval(datetime(2026, 12, 1, 12, 46))
    assert out["reached_1pct"] is False
    assert out["status"] == "open"
    # best after 12:46 is the 13:00 bar high 12.91
    assert out["max_change_pct"] == round((12.91 / 12.82 - 1) * 100, 2)


def test_without_sent_time_old_behaviour_credits_the_early_bar():
    out = _eval(None)
    assert out["reached_1pct"] is True


def test_on_time_card_still_counts_the_bar_it_arrives_in():
    # Sent ~45s after the 12:45 bar opened: that bar counts.
    assert first_tracked_bar(SIGNAL_AT, datetime(2026, 12, 1, 12, 45, 40)) == pd.Timestamp(f"{DAY} 12:45")
    # Sent well into a bar: tracking starts with the next one.
    assert first_tracked_bar(SIGNAL_AT, datetime(2026, 12, 1, 12, 49)) == pd.Timestamp(f"{DAY} 13:00")
    # Sent before/at the signal bar's close never starts earlier than the close.
    assert first_tracked_bar(SIGNAL_AT, datetime(2026, 12, 1, 12, 20)) == pd.Timestamp(f"{DAY} 12:30")
    assert first_tracked_bar(SIGNAL_AT, None) == pd.Timestamp(f"{DAY} 12:30")


def test_stop_before_the_card_was_sent_is_ignored():
    rows = [
        ("12:30", 12.82, 12.84, 12.30, 12.40),  # would hit SL 12.37, but before sending
        ("12:45", 12.83, 12.90, 12.82, 12.86),
    ]
    idx = pd.DatetimeIndex([pd.Timestamp(f"{DAY} {r[0]}") for r in rows])
    frame = pd.DataFrame(
        {"Open": [r[1] for r in rows], "High": [r[2] for r in rows],
         "Low": [r[3] for r in rows], "Close": [r[4] for r in rows]},
        index=idx,
    )
    out = evaluate_signal(
        direction="AL", entry=12.82, tp=13.08, sl=12.37,
        signal_at=SIGNAL_AT, sent_at=datetime(2026, 12, 1, 12, 46), frame=frame, now=NOW,
    )
    assert out["status"] == "open"


def test_sent_time_converts_utc_created_at_to_istanbul():
    class S:
        created_at = datetime(2026, 12, 1, 9, 46, 5)  # naive UTC from SQLite

    assert sent_time(S) == datetime(2026, 12, 1, 12, 46, 5)

    class A:
        created_at = datetime(2026, 12, 1, 9, 46, 5, tzinfo=timezone.utc)

    assert sent_time(A) == datetime(2026, 12, 1, 12, 46, 5)


def test_recheck_closed_corrects_old_rows_and_reopens_early_stop():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base, ViopSignal
    from app.services import viop_data

    frame = _vestl_frame()
    early = frame.copy()
    early.loc[pd.Timestamp(f"{DAY} 12:30"), "Low"] = 12.30  # crash before the card, then recovery
    frames = {"VESTL1!": frame, "EARLY1!": early}
    with tempfile.TemporaryDirectory() as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.db'}")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        orig_session, orig_fetch = viop_perf.SessionLocal, viop_data.fetch_ohlcv_batch_viop
        viop_perf.SessionLocal = Session
        viop_data.fetch_ohlcv_batch_viop = lambda symbols, tf: {s: frames[s] for s in symbols}
        try:
            db = Session()
            db.add(
                ViopSignal(
                    user_id=1, scheduled_scan_id=1, source_label="x", symbol="VESTL1!",
                    direction="AL", timeframe="15m", bar_key="k1", signal_at=SIGNAL_AT,
                    entry_price=12.82, tp_price=13.08, sl_price=12.37,
                    max_change_pct=1.01, reached_1pct=True, status="open",
                    created_at=datetime(2026, 12, 1, 9, 46),  # 12:46 Istanbul
                )
            )
            # Closed "stop" caused only by a bar before the card was sent.
            db.add(
                ViopSignal(
                    user_id=1, scheduled_scan_id=1, source_label="x", symbol="EARLY1!",
                    direction="AL", timeframe="15m", bar_key="k2", signal_at=SIGNAL_AT,
                    entry_price=12.82, tp_price=13.5, sl_price=12.37,
                    max_change_pct=0.0, reached_1pct=False, status="sl",
                    closed_at=datetime(2026, 12, 1, 12, 45),
                    created_at=datetime(2026, 12, 1, 9, 46),
                )
            )
            # Closed TP: still a TP after the fix, but the best move is recomputed.
            db.add(
                ViopSignal(
                    user_id=1, scheduled_scan_id=1, source_label="x", symbol="VESTL1!",
                    direction="AL", timeframe="15m", bar_key="k3", signal_at=SIGNAL_AT,
                    entry_price=12.50, tp_price=12.80, sl_price=12.30,
                    max_change_pct=2.4, reached_1pct=True, status="tp",
                    closed_at=datetime(2026, 12, 1, 13, 0),
                    created_at=datetime(2026, 12, 1, 9, 46),
                )
            )
            db.commit()
            db.close()

            stats = viop_perf.recheck_closed_signals(days=30, now=NOW)
            assert stats["rechecked"] == 2 and stats["changed"] == 2 and "error" not in stats

            db = Session()
            by = {s.bar_key: s for s in db.query(ViopSignal).all()}
            db.close()
            # k1 was open: not part of the closed-row pass
            assert by["k1"].status == "open" and by["k1"].reached_1pct is True
            # k2: the stop came from the 12:30 bar, before the 12:46 card -> reopened
            assert by["k2"].status == "open"
            assert by["k2"].closed_at is None
            # k3: still TP; max change recomputed from the 12:45 bar high 12.90
            assert by["k3"].status == "tp"
            assert by["k3"].max_change_pct == round((12.90 / 12.50 - 1) * 100, 2)
        finally:
            viop_perf.SessionLocal = orig_session
            viop_data.fetch_ohlcv_batch_viop = orig_fetch
            engine.dispose()
