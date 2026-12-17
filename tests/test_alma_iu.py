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


def test_alma_iu_hisse_example_is_long_only():
    path = Path("examples/alma_iu_3211_hisse.pine")
    code = path.read_text(encoding="utf-8")
    assert is_alma_iu_script(code)
    sig = extract_al_condition(code)
    assert sig is not None
    assert sig.source == "alma_iu"
    params = alma_iu_params_from_script(code, {"scan_side": "both"})
    assert params["allow_long"] is True
    assert params["allow_short"] is False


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


def test_alma_iu_tester_exposes_pine_inputs():
    from app.services.pine_params import pine_inputs_for_tester

    code = Path("examples/alma_iu_322.pine").read_text(encoding="utf-8")
    rows = pine_inputs_for_tester(code)
    names = {r["name"] for r in rows}
    for need in (
        "rr",
        "swing_left",
        "swing_right",
        "swing_lookback",
        "sl_mode",
        "tp_mode",
        "reverse_opp",
        "alma_len",
        "alma_offset",
        "alma_sigma",
        "per_len",
        "med_len",
        "med_mult",
        "use_s1",
        "s1",
        "s2",
        "s3",
        "imb_len",
        "trend_length",
        "rsi_length",
        "atr_len",
        "raise_stop",
        "rr_trigger",
        "beyond_pts",
        "trail_after",
        "flatten",
    ):
        assert need in names
    assert "lots" not in names
    assert "ColMode" not in names
    assert "ic_symbol" not in names


def test_pine_param_grid_expands_overrides():
    from app.services.script_optimizer import _pine_override_combos

    body = {
        "pine_param_grid": {
            "alma_len": {"type": "int", "enabled": True, "start": 20, "step": 4, "stop": 24},
            "reverse_opp": {"type": "bool", "enabled": True, "mode": "both", "value": False},
            "sl_mode": {
                "type": "string",
                "enabled": True,
                "value": "Touch",
                "values": ["Touch", "Bar close"],
            },
        }
    }
    combos = _pine_override_combos(body, max_combos=50)
    assert combos is not None
    assert len(combos) == 2 * 2 * 2
    assert any(c["alma_len"] == 24 and c["reverse_opp"] is True and c["sl_mode"] == "Bar close" for c in combos)


def test_session_minute_ranges_expand_to_hhmm_windows():
    from app.services.pine_params import pine_inputs_for_tester
    from app.services.script_optimizer import _session_values

    code = Path("examples/alma_iu_322.pine").read_text(encoding="utf-8")
    rows = {r["name"]: r for r in pine_inputs_for_tester(code)}
    assert rows["s1"]["type"] == "session"
    vals = _session_values(
        {
            "enabled": True,
            "start_from": 0,
            "start_step": 60,
            "start_to": 60,
            "end_from": 420,
            "end_step": 60,
            "end_to": 480,
        }
    )
    assert "0000-0700" in vals
    assert "0000-0800" in vals
    assert "0100-0800" in vals
    assert "0000-0000" not in vals
