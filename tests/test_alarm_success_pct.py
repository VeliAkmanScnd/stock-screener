from app.services.alarm_service import (
    build_scan_config,
    format_rr_label,
    format_success_pct_label,
    format_trade_count_label,
    normalize_rr,
    normalize_success_pct,
    normalize_trade_count,
)
from app.services.scan_executor import config_to_json, scan_body_from_dict
from app.services.telegram_service import format_signal_telegram_card


def test_normalize_success_pct_clamps_and_parses():
    assert normalize_success_pct(None) is None
    assert normalize_success_pct("") is None
    assert normalize_success_pct("  ") is None
    assert normalize_success_pct("72%") == 72.0
    assert normalize_success_pct("72,5") == 72.5
    assert normalize_success_pct(150) == 100.0
    assert normalize_success_pct(-3) == 0.0


def test_format_success_pct_label_na_when_empty():
    assert format_success_pct_label(None) == "N/A"
    assert format_success_pct_label("") == "N/A"
    assert format_success_pct_label(72) == "72%"
    assert format_success_pct_label(72.5) == "72.5%"


def test_normalize_trade_count_and_rr():
    assert normalize_trade_count(None) is None
    assert normalize_trade_count("") is None
    assert normalize_trade_count("48") == 48
    assert normalize_trade_count("48,0") == 48
    assert normalize_trade_count(-2) == 0
    assert normalize_rr(None) is None
    assert normalize_rr("") is None
    assert normalize_rr("1,8") == 1.8
    assert normalize_rr(2) == 2.0
    assert normalize_rr(-1) == 0.0
    assert format_trade_count_label(None) == "N/A"
    assert format_trade_count_label(48) == "48"
    assert format_rr_label(None) == "N/A"
    assert format_rr_label(1.8) == "1.8"
    assert format_rr_label(2) == "2"


def test_build_scan_config_stores_success_pct():
    cfg = build_scan_config(
        pine_script_id=1,
        pine_input_overrides={},
        contracts=["AEFES1!"],
        timeframe="15m",
        success_pct="81",
    )
    assert cfg["success_pct"] == 81.0
    empty = build_scan_config(
        pine_script_id=1,
        pine_input_overrides={},
        contracts=["AEFES1!"],
        timeframe="15m",
        success_pct=None,
    )
    assert empty["success_pct"] is None


def test_config_to_json_keeps_alarm_success_pct():
    cfg = build_scan_config(
        pine_script_id=7,
        pine_input_overrides={"ha_len": 84},
        contracts=["AEFES1!"],
        timeframe="15m",
        success_pct=72,
        trade_count="48",
        rr="1,8",
    )
    stored = scan_body_from_dict(__import__("json").loads(config_to_json(cfg)))
    assert stored["alarm"] is True
    assert stored["success_pct"] == 72.0
    assert stored["trade_count"] == 48
    assert stored["rr"] == 1.8
    # Blank stays null so edit form can show empty / Telegram N/A.
    cfg2 = build_scan_config(
        pine_script_id=7,
        pine_input_overrides={},
        contracts=["AEFES1!"],
        timeframe="15m",
        success_pct=None,
    )
    stored2 = scan_body_from_dict(__import__("json").loads(config_to_json(cfg2)))
    assert stored2["success_pct"] is None
    assert stored2["trade_count"] is None
    assert stored2["rr"] is None


def test_telegram_card_includes_success_or_na():
    with_pct = format_signal_telegram_card(
        "AEFES1!",
        100.0,
        "AL",
        market="viop",
        scan_name="AEFES Bias",
        success_pct=72,
        include_success_pct=True,
        trade_count=48,
        rr=1.8,
    )
    assert "Başarı\t: 72%" in with_pct
    assert "İşlem\t: 48" in with_pct
    assert "R/R\t: 1.8" in with_pct
    blank = format_signal_telegram_card(
        "AEFES1!",
        100.0,
        "AL",
        market="viop",
        scan_name="AEFES Bias",
        success_pct=None,
        include_success_pct=True,
    )
    assert "Başarı\t: N/A" in blank
    assert "İşlem\t: N/A" in blank
    assert "R/R\t: N/A" in blank
    hidden = format_signal_telegram_card(
        "AEFES1!",
        100.0,
        "AL",
        market="viop",
        scan_name="Normal tarama",
    )
    assert "Başarı" not in hidden
    assert "İşlem" not in hidden
    assert "R/R" not in hidden
