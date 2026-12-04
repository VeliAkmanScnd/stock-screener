"""Tests for saving and trimming Market Bias tester history (top 10%, min 100)."""

import json
import tempfile
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base, OptimizeHistory
from app.services.bias_optimizer import save_optimize_history, trim_results_for_history


def _row(i: int, *, pf: float, wr: float, passed: bool = True) -> dict:
    return {
        "rank": i,
        "passed": passed,
        "profit_factor": pf,
        "win_rate": wr,
        "net_profit_pct": pf * 5.0,
        "max_drawdown": 5.0,
        "trades": 20,
        "params": {"ha_len": i},
    }


def test_points_exit_mode_uses_absolute_price_distance():
    import pandas as pd

    from app.services.bias_optimizer import build_grid
    from app.services.pine_market_bias import market_bias_series

    grid = build_grid({"exit_mode": "Points", "tp_pct": [0.0020], "sl_pct": [0.0010]})
    assert grid["exit_mode"] == ["Points"]
    assert len(grid["rr_mult"]) == 1 and len(grid["swing_bars"]) == 1

    # Synthetic EURUSD-like wave that triggers a long/short and hits +-0.0020 TP.
    import math

    idx = pd.date_range("2026-10-01 09:00", periods=200, freq="5min")
    prices = [1.1000 + 0.0150 * math.sin(i / 10.0) for i in range(200)]
    df = pd.DataFrame(
        {
            "Open": [prices[0]] + prices[:-1],
            "High": [p + 0.0005 for p in prices],
            "Low": [p - 0.0005 for p in prices],
            "Close": prices,
            "Volume": 100.0,
        },
        index=idx,
    )
    out = market_bias_series(
        df,
        ha_len=10,
        ha_len2=5,
        osc_len=5,
        ha_htf="",
        exit_mode="Points",
        tp_pct=0.0020,
        sl_pct=0.0010,
    )
    targets = [t for t in out["trades"] if t["reason"] == "target"]
    assert targets, "expected at least one Points target hit"
    t0 = targets[0]
    diff = (t0["exit"] - t0["entry"]) if t0["side"] == "long" else (t0["entry"] - t0["exit"])
    assert abs(diff - 0.0020) < 1e-6


def test_trim_keeps_at_least_100_or_all_if_fewer():
    small = [_row(i, pf=1.0 + i * 0.01, wr=50.0) for i in range(40)]
    assert len(trim_results_for_history(small)) == 40

    medium = [_row(i, pf=1.0 + i * 0.01, wr=50.0) for i in range(300)]
    kept = trim_results_for_history(medium)
    assert len(kept) == 100
    assert kept[0]["profit_factor"] == medium[-1]["profit_factor"]


def test_trim_keeps_top_10_percent_when_over_1000():
    big = [_row(i, pf=1.0 + i * 0.001, wr=45.0 + (i % 50)) for i in range(1500)]
    kept = trim_results_for_history(big)
    assert len(kept) == 150
    assert kept[0]["profit_factor"] >= kept[-1]["profit_factor"]


def test_save_optimize_history_persists_trimmed_payload():
    with tempfile.TemporaryDirectory() as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 'h.db'}")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        orig = database.SessionLocal
        database.SessionLocal = Session
        try:
            rows = [_row(i, pf=1.0 + i * 0.02, wr=55.0) for i in range(150)]
            result = {
                "symbol": "EURUSD",
                "timeframe": "7m",
                "period": "60d",
                "bars": 500,
                "from": "2026-10-01",
                "to": "2026-12-01",
                "tested": 150,
                "passed": 150,
                "grid_size": 150,
                "results": rows,
            }
            hid = save_optimize_history(7, result)
            assert hid is not None

            db = Session()
            rec = db.get(OptimizeHistory, hid)
            assert rec is not None
            assert rec.user_id == 7
            assert rec.symbol == "EURUSD"
            assert rec.timeframe == "7m"
            assert rec.saved_count == 100
            assert rec.best_pf == rows[-1]["profit_factor"]
            payload = json.loads(rec.payload_json)
            assert len(payload["results"]) == 100
            assert payload["total_results"] == 150
            db.close()
        finally:
            database.SessionLocal = orig
            engine.dispose()
