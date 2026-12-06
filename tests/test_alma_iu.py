"""ALMA_IU engine fingerprint + basic signal/trade smoke tests."""

from pathlib import Path

import pandas as pd

from app.services.pine_alma_iu import (
    alma_iu_params_from_script,
    alma_iu_series,
    alma_iu_snapshot,
    is_alma_iu_script,
)
from app.services.pine_parser import extract_al_condition


def _sample_ohlcv(n: int = 400) -> pd.DataFrame:
    idx = pd.date_range("2026-11-02 02:00", periods=n, freq="3min")
    # Mild up then down so both IU sides can appear.
    close = pd.Series(range(n), dtype=float) * 0.05 + 2600
    close.iloc[n // 2 :] = close.iloc[n // 2] - pd.Series(range(n // 2), dtype=float) * 0.04
    high = close + 0.3
    low = close - 0.3
    open_ = close.shift(1).fillna(close.iloc[0])
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": 1.0},
        index=idx,
    )


def test_alma_iu_example_is_detected():
    path = Path("examples/alma_iu_322.pine")
    code = path.read_text(encoding="utf-8")
    assert is_alma_iu_script(code)
    sig = extract_al_condition(code)
    assert sig is not None
    assert sig.source == "alma_iu"


def test_alma_iu_params_and_series_run():
    code = Path("examples/alma_iu_322.pine").read_text(encoding="utf-8")
    params = alma_iu_params_from_script(code, {"scan_side": "both"})
    assert params["alma_len"] == 24
    assert params["rr"] == 1.0
    df = _sample_ohlcv()
    series = alma_iu_series(df, **params)
    assert "buy_sig" in series and "sell_sig" in series
    assert "trades" in series
    snap = alma_iu_snapshot(df, **params)
    assert "alma_iu_buy" in snap
    assert "pine_al" in snap
