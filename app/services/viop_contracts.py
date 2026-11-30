"""Daily VIOP calculator contract refresh: live prices + Oyak margin rates → leverage."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

from app.config import BASE_DIR, STORAGE_DIR
from app.services.ticker_format import clean_viop_symbol, viop_underlying

logger = logging.getLogger(__name__)

SEED_PATH = BASE_DIR / "app" / "data" / "viop_contracts_seed.json"
SNAPSHOT_DIR = STORAGE_DIR / "viop_contracts"
SNAPSHOT_PATH = SNAPSHOT_DIR / "latest.json"
OSMANLI_URL = (
    "https://www.osmanlimenkul.com.tr/hisse-ve-viop/"
    "hisse-ve-viop-urunlerimiz/hisse-turev/viop-teminat-ve-limit-bilgileri"
)
# Birincil kaynak: Oyak Yatırım "başlangıç teminatları ve kaldıraç oranları".
OYAK_URL = "https://www.oyakyatirim.com.tr/viop/baslangic-teminatlari-kaldirac-oranlari"
# Oyak sayfasında bundan az satır çözülürse sayfa değişmiş sayılır (Osmanlı'ya düş).
OYAK_MIN_ROWS = 20

# Calculator ticker → VIOP board underlying (and reverse aliases).
CALC_TO_BOARD = {
    "BIST30": "XU030",
    "XAUTRY": "XAUTRYM",
}
BOARD_TO_CALC = {v: k for k, v in CALC_TO_BOARD.items()}
# Osmanlı / board symbols that map to calculator tickers.
RATE_ALIASES = {
    "XU030": "BIST30",
    "XAUTRYM": "XAUTRY",
}


class _RateTableParser(HTMLParser):
    """Extract symbol → margin rate % pairs from Osmanlı HTML tables."""

    def __init__(self) -> None:
        super().__init__()
        self.in_td = False
        self.cells: list[str] = []
        self.row: list[str] = []
        self.rates: dict[str, float] = {}

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "td":
            self.in_td = True
            self.cells = []
        elif tag == "tr":
            self.row = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self.in_td:
            self.in_td = False
            text = " ".join(self.cells).strip()
            self.row.append(text)
        elif tag == "tr" and len(self.row) >= 2:
            sym = re.sub(r"\s+", "", self.row[0]).upper()
            rate_txt = self.row[1]
            # Only PSR rows contain "%"; skip azami kontrat limit tables.
            if re.fullmatch(r"[A-Z0-9]{2,10}", sym) and "%" in rate_txt:
                m = re.search(r"%\s*([0-9]+(?:[.,][0-9]+)?)", rate_txt)
                if m:
                    rate = float(m.group(1).replace(",", "."))
                    if 1.0 <= rate <= 80.0:
                        self.rates[sym] = rate
            self.row = []

    def handle_data(self, data: str) -> None:
        if self.in_td:
            self.cells.append(data)


class _TableRowsParser(HTMLParser):
    """Collect every <tr> of every <table> as a list of cell texts."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _tr_number(text: str) -> float | None:
    """'14.903,00 TL' / '7,37' → float (Turkish decimal comma)."""
    cleaned = re.sub(r"[^\d,.\-]", "", text or "")
    if not cleaned:
        return None
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_oyak_margin_html(html: str) -> dict[str, dict[str, float]]:
    """
    Oyak tabloları: Dayanak Varlık | Teminat | Fiyat | Kaldıraç.

    Dönüş: ``{ticker: {"rate_pct", "margin", "price", "leverage"}}``.
    Teminat oranı kaldıraçtan türetilir (rate = 100 / kaldıraç); kaldıraç iki
    ondalıklı, teminat ise tam sayıya yuvarlı yayınlandığından en hassas olanı budur.
    """
    parser = _TableRowsParser()
    parser.feed(html)
    out: dict[str, dict[str, float]] = {}
    for row in parser.rows:
        if len(row) < 4:
            continue
        sym = re.sub(r"\s+", "", row[0]).upper()
        if not re.fullmatch(r"[A-Z0-9]{2,10}", sym):
            continue
        margin = _tr_number(row[1])
        price = _tr_number(row[2])
        leverage = _tr_number(row[3])
        if not margin or not price or not leverage or leverage <= 1.0:
            continue
        rate = 100.0 / leverage
        if not (1.0 <= rate <= 80.0):
            continue
        calc = RATE_ALIASES.get(sym, sym)
        out[calc] = {
            "rate_pct": round(rate, 4),
            "margin": margin,
            "price": price,
            "leverage": leverage,
        }
    return out


def fetch_oyak_table(timeout: float = 25.0) -> dict[str, dict[str, float]]:
    """Oyak tablosu (oran, teminat, fiyat, kaldıraç). Hata/şüpheli sayfada boş dict."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(
                OYAK_URL,
                headers={"User-Agent": "Mozilla/5.0 (TradeLABtr viop-contracts-refresh)"},
            )
            resp.raise_for_status()
            parsed = parse_oyak_margin_html(resp.text)
    except Exception as exc:
        logger.warning("Oyak teminat oranları alınamadı: %s", exc)
        return {}
    if len(parsed) < OYAK_MIN_ROWS:
        logger.warning("Oyak sayfası beklenenden az satır verdi (%d); yok sayıldı", len(parsed))
        return {}
    logger.info("Oyak margin rates: %d symbols", len(parsed))
    return parsed


def fetch_oyak_margin_rates(timeout: float = 25.0) -> dict[str, float]:
    """Oyak Yatırım başlangıç teminat oranları (%). Hata/şüpheli sayfada boş dict."""
    return {sym: row["rate_pct"] for sym, row in fetch_oyak_table(timeout).items()}


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("VIOP contracts JSON read failed %s: %s", path, exc)
        return None


def _seed_contracts() -> list[dict[str, Any]]:
    data = _load_json(SEED_PATH) or {}
    rows = data.get("contracts") or []
    return [dict(r) for r in rows if r.get("ticker")]


def _normalize_contract(row: dict[str, Any]) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").strip().upper()
    price = float(row.get("price") or 0)
    margin = float(row.get("margin") or 0)
    multiplier = float(row.get("multiplier") or 0)
    rate = row.get("margin_rate_pct")
    if rate is None and price > 0 and multiplier > 0 and margin > 0:
        rate = margin / (price * multiplier) * 100
    rate_f = float(rate or 0)
    if price > 0 and multiplier > 0 and rate_f > 0:
        margin = round(price * multiplier * rate_f / 100, 2)
        leverage = round((price * multiplier) / margin, 2) if margin else 0.0
    else:
        leverage = float(row.get("leverage") or 0)
    out = {
        "ticker": ticker,
        "name": str(row.get("name") or ticker),
        "margin": margin,
        "price": price,
        "leverage": leverage,
        "multiplier": multiplier,
        "currency": str(row.get("currency") or "TL"),
        "group": str(row.get("group") or "pay"),
        "margin_rate_pct": round(rate_f, 4),
    }
    if row.get("rate_source"):
        out["rate_source"] = str(row["rate_source"])
    return out


def load_snapshot() -> dict[str, Any]:
    """Latest snapshot, or seed fallback."""
    data = _load_json(SNAPSHOT_PATH)
    if data and data.get("contracts"):
        return data
    contracts = [_normalize_contract(r) for r in _seed_contracts()]
    return {
        "updated_at": None,
        "source": "seed",
        "price_updates": 0,
        "rate_updates": 0,
        "contracts": contracts,
    }


def fetch_board_prices() -> dict[str, float]:
    """Front-month last price per board underlying (max volume)."""
    import borsapy as bp

    board = bp.VIOP()
    frames = [
        board.index_futures,
        board.stock_futures,
        board.currency_futures,
        board.commodity_futures,
    ]
    best: dict[str, tuple[float, float]] = {}
    for frame in frames:
        if frame is None or frame.empty:
            continue
        for _, row in frame.iterrows():
            code = clean_viop_symbol(row.get("code") or "")
            if not code.startswith("F_"):
                continue
            und = viop_underlying(code)
            if not und:
                continue
            # Strip trailing month letter quirks like XAUTRYM already handled by und.
            try:
                price = float(row.get("price") or 0)
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            vol = float(row.get("volume_qty") or 0) or 0.0
            prev = best.get(und)
            if prev is None or vol > prev[1]:
                best[und] = (price, vol)

    out: dict[str, float] = {}
    for und, (price, _) in best.items():
        calc = BOARD_TO_CALC.get(und, und)
        out[calc] = price
        out[und] = price
    return out


def fetch_osmanli_margin_rates(timeout: float = 25.0) -> dict[str, float]:
    """Broker PSR-style margin rates (%). Empty dict on failure."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(
                OSMANLI_URL,
                headers={"User-Agent": "TradeLABtr/1.0 (+viop-contracts-refresh)"},
            )
            resp.raise_for_status()
            html = resp.text
    except Exception as exc:
        logger.warning("Osmanlı teminat oranları alınamadı: %s", exc)
        return {}

    parser = _RateTableParser()
    try:
        parser.feed(html)
    except Exception as exc:
        logger.warning("Osmanlı HTML parse failed: %s", exc)
        return {}

    mapped: dict[str, float] = {}
    for sym, rate in parser.rates.items():
        if rate <= 0 or rate > 100:
            continue
        calc = RATE_ALIASES.get(sym, sym)
        mapped[calc] = rate
    logger.info("Osmanlı margin rates: %d symbols", len(mapped))
    return mapped


def refresh_viop_contracts(*, force: bool = True) -> dict[str, Any]:
    """
    Refresh prices from borsapy VIOP board and margin rates from Oyak (Osmanlı fallback).
    Recomputes margin TL and leverage. Keeps previous snapshot on total failure.
    """
    del force  # always rebuild from seed+previous+live
    base_rows = {c["ticker"]: c for c in _seed_contracts()}
    prev = load_snapshot()
    for row in prev.get("contracts") or []:
        t = str(row.get("ticker") or "").upper()
        if t and t in base_rows:
            # Prefer last known live price/rate as starting point.
            base_rows[t] = {**base_rows[t], **row, "ticker": t}

    prices: dict[str, float] = {}
    rates: dict[str, float] = {}
    price_err = None
    rate_err = None
    try:
        prices = fetch_board_prices()
    except Exception as exc:
        price_err = str(exc)
        logger.exception("VIOP board prices failed")
    rate_sources: dict[str, str] = {}
    oyak_table: dict[str, dict[str, float]] = {}
    try:
        # Birincil: Oyak. Oyak'ta olmayan sembolleri Osmanlı ile tamamla.
        oyak_table = fetch_oyak_table()
        oyak_rates = {sym: row["rate_pct"] for sym, row in oyak_table.items()}
        rates = dict(oyak_rates)
        rate_sources = {sym: "oyak" for sym in oyak_rates}
        if len(oyak_rates) < len(base_rows):
            for sym, rate in fetch_osmanli_margin_rates().items():
                if sym not in rates:
                    rates[sym] = rate
                    rate_sources[sym] = "osmanli"
        if not oyak_rates:
            rate_err = "Oyak alınamadı; Osmanlı kullanıldı"
    except Exception as exc:
        rate_err = str(exc)
        logger.exception("VIOP margin rates failed")

    price_updates = 0
    rate_updates = 0
    contracts: list[dict[str, Any]] = []
    for ticker in sorted(base_rows.keys()):
        row = dict(base_rows[ticker])
        if ticker in prices:
            row["price"] = float(prices[ticker])
            price_updates += 1
        elif ticker in oyak_table and oyak_table[ticker].get("price"):
            # Tahtada olmayan kontratlar (USD pariteler/metaller, CNH, RUB): eski sabit
            # fiyat yerine Oyak sayfasındaki güncel fiyat.
            row["price"] = float(oyak_table[ticker]["price"])
            price_updates += 1
        if ticker in rates:
            row["margin_rate_pct"] = float(rates[ticker])
            row["rate_source"] = rate_sources.get(ticker, "osmanli")
            rate_updates += 1
        contracts.append(_normalize_contract(row))
    oyak_count = sum(1 for src in rate_sources.values() if src == "oyak")

    if not contracts:
        raise ValueError("VIOP kontrat listesi boş")

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source": "live",
        "price_updates": price_updates,
        "rate_updates": rate_updates,
        "rate_source": (
            "oyak" if oyak_count and oyak_count == rate_updates
            else "karma" if oyak_count
            else "osmanli" if rate_updates
            else "eski"
        ),
        "price_error": price_err,
        "rate_error": rate_err,
        "contracts": contracts,
    }
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SNAPSHOT_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(SNAPSHOT_PATH)
    logger.info(
        "VIOP contracts refreshed: %d contracts, prices=%d rates=%d",
        len(contracts),
        price_updates,
        rate_updates,
    )
    return {
        "ok": True,
        "updated_at": payload["updated_at"],
        "contracts": len(contracts),
        "price_updates": price_updates,
        "rate_updates": rate_updates,
        "price_error": price_err,
        "rate_error": rate_err,
        "path": str(SNAPSHOT_PATH),
    }


def get_viop_contracts_payload() -> dict[str, Any]:
    """API payload; refresh once if no snapshot yet."""
    data = load_snapshot()
    if data.get("source") == "seed" or not data.get("updated_at"):
        try:
            refresh_viop_contracts()
            data = load_snapshot()
        except Exception:
            logger.exception("VIOP contracts warm refresh failed; serving seed")
    # Strip internal-only fields for clients if needed — keep rates for transparency.
    return {
        "updated_at": data.get("updated_at"),
        "source": data.get("source"),
        "price_updates": data.get("price_updates"),
        "rate_updates": data.get("rate_updates"),
        "rate_source": data.get("rate_source"),
        "contracts": data.get("contracts") or [],
    }
