"""Oyak Yatırım VİOP başlangıç teminat tablosu ayrıştırma ve refresh önceliği."""

from __future__ import annotations

import json

from app.services import viop_contracts as vc

SAMPLE = """
<table>
<tr><th>Dayanak Varlık</th><th>Teminat</th><th>Fiyat</th><th>Kaldıraç</th></tr>
<tr><td>BIST30</td><td>20220 TL</td><td>14.903,00</td><td>7,37</td></tr>
<tr><td>XAUTRY</td><td>1177 TL</td><td>6472,00</td><td>5,50</td></tr>
<tr><td>XPDUSD</td><td>311 USD</td><td>936,00</td><td>3,01</td></tr>
<tr><td>THYAO</td><td>4875 TL</td><td>335,45</td><td>6,88</td></tr>
<tr><td>BOZUK</td><td>- </td><td>1,00</td><td>0,00</td></tr>
</table>
<table><tr><td></td><td>www.oyak.com.tr</td></tr></table>
"""


def test_parse_oyak_rows() -> None:
    rows = vc.parse_oyak_margin_html(SAMPLE)
    assert set(rows) == {"BIST30", "XAUTRY", "XPDUSD", "THYAO"}
    assert rows["BIST30"]["margin"] == 20220.0
    assert rows["BIST30"]["price"] == 14903.0
    assert rows["BIST30"]["leverage"] == 7.37
    # oran = 100 / kaldıraç
    assert abs(rows["BIST30"]["rate_pct"] - 100 / 7.37) < 1e-3
    assert abs(rows["THYAO"]["rate_pct"] - 14.5349) < 1e-3
    # USD teminatlı satır da çözülür
    assert rows["XPDUSD"]["margin"] == 311.0


def test_parse_oyak_empty_or_garbage() -> None:
    assert vc.parse_oyak_margin_html("<html>yok</html>") == {}
    assert vc.parse_oyak_margin_html("<table><tr><td>A</td></tr></table>") == {}


def test_refresh_prefers_oyak_over_osmanli(tmp_path, monkeypatch) -> None:
    snap_dir = tmp_path / "viop"
    monkeypatch.setattr(vc, "SNAPSHOT_DIR", snap_dir)
    monkeypatch.setattr(vc, "SNAPSHOT_PATH", snap_dir / "latest.json")
    monkeypatch.setattr(vc, "fetch_board_prices", lambda: {"THYAO": 300.0, "BIST30": 15000.0})
    monkeypatch.setattr(
        vc,
        "fetch_oyak_table",
        lambda: {
            "THYAO": {"rate_pct": 14.5, "margin": 4350.0, "price": 310.0, "leverage": 6.9},
            "XAUUSD": {"rate_pct": 14.16, "margin": 522.0, "price": 3684.5, "leverage": 7.06},
        },
    )
    monkeypatch.setattr(
        vc,
        "fetch_osmanli_margin_rates",
        lambda: {"THYAO": 99.0, "BIST30": 12.0},
    )

    result = vc.refresh_viop_contracts()
    assert result["ok"]
    data = json.loads((snap_dir / "latest.json").read_text(encoding="utf-8"))
    by = {c["ticker"]: c for c in data["contracts"]}

    thy = by["THYAO"]
    assert thy["rate_source"] == "oyak"
    assert thy["margin_rate_pct"] == 14.5
    assert thy["price"] == 300.0
    assert thy["margin"] == round(300.0 * 100 * 14.5 / 100, 2)
    assert thy["leverage"] == round(300.0 * 100 / thy["margin"], 2)

    # Tahtada fiyatı olmayan kontrat: Oyak sayfasındaki fiyat kullanılır
    gold = by["XAUUSD"]
    assert gold["price"] == 3684.5
    assert gold["margin"] == round(3684.5 * 1 * 14.16 / 100, 2)

    # Oyak'ta olmayan sembol Osmanlı ile tamamlanır
    assert by["BIST30"]["rate_source"] == "osmanli"
    assert by["BIST30"]["margin_rate_pct"] == 12.0
    assert data["rate_source"] == "karma"


def test_refresh_oyak_failure_falls_back_to_osmanli(tmp_path, monkeypatch) -> None:
    snap_dir = tmp_path / "viop"
    monkeypatch.setattr(vc, "SNAPSHOT_DIR", snap_dir)
    monkeypatch.setattr(vc, "SNAPSHOT_PATH", snap_dir / "latest.json")
    monkeypatch.setattr(vc, "fetch_board_prices", lambda: {})
    monkeypatch.setattr(vc, "fetch_oyak_table", lambda: {})
    monkeypatch.setattr(vc, "fetch_osmanli_margin_rates", lambda: {"THYAO": 17.0})

    vc.refresh_viop_contracts()
    data = json.loads((snap_dir / "latest.json").read_text(encoding="utf-8"))
    thy = next(c for c in data["contracts"] if c["ticker"] == "THYAO")
    assert thy["rate_source"] == "osmanli"
    assert thy["margin_rate_pct"] == 17.0
    assert data["rate_source"] == "osmanli"
    assert "Osmanlı" in (data["rate_error"] or "")


def test_seed_matches_oyak_marker() -> None:
    seed = vc._seed_contracts()
    assert len(seed) >= 60
    assert all(c.get("rate_source") == "oyak" for c in seed)
    for c in seed:
        assert c["margin_rate_pct"] > 1.0
