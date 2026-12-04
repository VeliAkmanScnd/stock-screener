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
