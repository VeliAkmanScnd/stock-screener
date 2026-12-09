"""Telegram Bot API — scheduled scan result messages."""

from __future__ import annotations

import logging
import re
from io import BytesIO

import httpx

from app.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, _normalize_telegram_bot_token
from app.services.http_ssl import default_ssl_context
from app.services.schedule_helpers import normalize_schedule_type
from app.services.ticker_format import (
    clean_bist_symbol,
    clean_fx_symbol,
    clean_us_symbol,
    clean_viop_symbol,
    is_binance_universe,
    is_bist_universe,
    is_fx_universe,
    is_viop_universe,
    to_binance_pair,
    to_viop_continuous_symbol,
)
from app.services.track_levels import TIMEFRAME_LEVEL_BENCHMARKS

logger = logging.getLogger(__name__)

_TG_API = "https://api.telegram.org"
_MSG_LIMIT = 3900
_VIOP_TP_PCT = 0.04
_VIOP_SL_PCT = 0.03
_EXCHANGE_LABELS = {
    "bist": "BIST",
    "viop": "VIOP",
    "nasdaq": "NASDAQ",
    "nyse": "NYSE",
    "sp500": "S&P 500",
    "all_us": "NASDAQ + NYSE + S&P 500",
    "binance": "Binance",
    "fx": "FX",
    "custom": "Özel",
}


def _fx_digits(symbol: str) -> int:
    pair = clean_fx_symbol(symbol)
    if pair == "XAUUSD":
        return 2
    if pair in ("USDJPY", "XAGUSD"):
        return 3
    return 5


def _bot_token(override: str | None = None) -> str:
    return _normalize_telegram_bot_token(override or "") or _normalize_telegram_bot_token(
        TELEGRAM_BOT_TOKEN
    )


def telegram_configured() -> bool:
    return bool(_bot_token() and parse_chat_ids(TELEGRAM_CHAT_ID))


def split_telegram_paste(raw: str | None) -> tuple[str | None, str | None]:
    """Split 'TOKEN-5005450345' or a getUpdates URL into (token, chat_id)."""
    if not raw or not str(raw).strip():
        return None, None
    text = (
        str(raw)
        .strip()
        .replace(" ", "")
        .replace("\u2212", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )
    url = re.search(r"(?:https?://)?api\.telegram\.org/bot([^/\s]+)", text, re.I)
    if url:
        text = url.group(1)
    if text.lower().startswith("bot") and len(text) > 3 and text[3].isdigit():
        text = text[3:]
    glued = re.fullmatch(r"(\d+:[A-Za-z0-9_-]+?)(-\d{6,})", text)
    if glued:
        return _normalize_telegram_bot_token(glued.group(1)), glued.group(2)
    if re.fullmatch(r"-?\d{6,}", text):
        return None, text
    if ":" in text:
        return _normalize_telegram_bot_token(text), None
    return None, None


def merge_telegram_credentials(
    token: str | None, chat: str | None
) -> tuple[str | None, str | None]:
    t1, c1 = split_telegram_paste(token)
    t2, c2 = split_telegram_paste(chat)
    return t1 or t2, c2 or c1


def parse_chat_ids(raw: str | None) -> list[str]:
    if not raw or not str(raw).strip():
        return []
    _token, glued_chat = split_telegram_paste(raw)
    text = (
        str(raw)
        .strip()
        .replace("\u2212", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )
    text = re.sub(r"-\s+", "-", text)
    parts = re.split(r"[,;\s]+", text)
    ids = [p for p in parts if re.fullmatch(r"-?\d+", p)]
    if not ids and glued_chat:
        return [glued_chat]
    return ids


def normalize_telegram_storage(raw: str | None) -> str | None:
    ids = parse_chat_ids(raw)
    return ", ".join(ids) if ids else None


def _html_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _api_url(method: str, token: str | None = None) -> str:
    return f"{_TG_API}/bot{_bot_token(token)}/{method}"


class TelegramApiError(RuntimeError):
    """Telegram Bot API error; may carry migrate_to_chat_id after a group→supergroup upgrade."""

    def __init__(self, message: str, *, migrate_to_chat_id: int | None = None):
        super().__init__(message)
        self.migrate_to_chat_id = migrate_to_chat_id


def _migrate_chat_id(data: dict) -> int | None:
    params = data.get("parameters") if isinstance(data, dict) else None
    if not isinstance(params, dict):
        return None
    raw = params.get("migrate_to_chat_id")
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _raise_if_failed(data: dict, context: str) -> None:
    if data.get("ok"):
        return
    desc = str(data.get("description") or data.get("error_code") or "Telegram API hatası")
    migrate = _migrate_chat_id(data)
    if migrate is not None:
        desc = (
            f"{desc} — grup süpergruba yükselmiş. Yeni chat id: {migrate}. "
            "VPS .env TELEGRAM_CHAT_ID ve alarm/tarama Telegram alanını buna güncelleyin."
        )
    raise TelegramApiError(f"{context}: {desc}", migrate_to_chat_id=migrate)


def _post(
    method: str,
    *,
    json: dict | None = None,
    data: dict | None = None,
    files=None,
    bot_token: str | None = None,
) -> dict:
    with httpx.Client(timeout=45, verify=default_ssl_context()) as client:
        res = client.post(_api_url(method, bot_token), json=json, data=data, files=files)
        try:
            payload = res.json()
        except Exception:
            res.raise_for_status()
            raise RuntimeError(f"Telegram yanıtı okunamadı ({res.status_code})") from None
        _raise_if_failed(payload, f"Telegram {method}")
        return payload


def _post_with_chat_migration(
    method: str,
    *,
    chat_id: str,
    json: dict | None = None,
    data: dict | None = None,
    files=None,
    bot_token: str | None = None,
) -> dict:
    """Post once; if Telegram says the group migrated, retry with the new chat id."""
    try:
        return _post(method, json=json, data=data, files=files, bot_token=bot_token)
    except TelegramApiError as exc:
        new_id = exc.migrate_to_chat_id
        if new_id is None or str(new_id) == str(chat_id):
            raise
        logger.warning(
            "Telegram chat migrated %s → %s; retrying %s once. Update TELEGRAM_CHAT_ID / alarm chat.",
            chat_id,
            new_id,
            method,
        )
        if json is not None:
            json = {**json, "chat_id": str(new_id)}
        if data is not None:
            data = {**data, "chat_id": str(new_id)}
        return _post(method, json=json, data=data, files=files, bot_token=bot_token)


def send_telegram_text(
    chat_id: str, text: str, *, parse_mode: str | None = "HTML", bot_token: str | None = None
) -> None:
    payload: dict[str, object] = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    _post_with_chat_migration("sendMessage", chat_id=chat_id, json=payload, bot_token=bot_token)


def send_telegram_document(
    chat_id: str,
    *,
    filename: str,
    content: str,
    caption: str | None = None,
    bot_token: str | None = None,
) -> None:
    files = {
        "document": (filename, BytesIO(content.encode("utf-8")), "text/plain"),
    }
    data: dict[str, str] = {"chat_id": str(chat_id)}
    if caption:
        data["caption"] = caption[:1024]
    _post_with_chat_migration(
        "sendDocument", chat_id=str(chat_id), data=data, files=files, bot_token=bot_token
    )


def _tr_price(value: float, digits: int = 2) -> str:
    return f"{float(value):.{int(digits)}f}".replace(".", ",")


def _signal_level(signals: dict | None, key: str) -> float | None:
    if not isinstance(signals, dict):
        return None
    try:
        value = float(signals.get(key))
    except (TypeError, ValueError):
        return None
    if value != value or value <= 0:
        return None
    return value


def _signal_direction(signals: dict | None) -> str | None:
    """Return AL/SAT, or None when the row has no engine buy/sell flag."""
    sig = signals or {}
    buy = bool(
        sig.get("bias_ts_buy")
        or sig.get("bag_buy")
        or sig.get("market_bias_buy")
        or sig.get("guven_buy")
        or sig.get("strong_buy")
        or sig.get("buy")
    )
    sell = bool(
        sig.get("bias_ts_sell")
        or sig.get("bag_sell")
        or sig.get("market_bias_sell")
        or sig.get("guven_sell")
        or sig.get("strong_sell")
        or sig.get("sell")
    )
    if buy and sell:
        side = str(
            sig.get("bias_ts_side")
            or sig.get("bag_side")
            or sig.get("market_bias_side")
            or sig.get("guven_side")
            or sig.get("strong_side")
            or sig.get("side")
            or "buy"
        ).strip().lower()
        return "SAT" if side == "sell" else "AL"
    if sell:
        return "SAT"
    if buy:
        return "AL"
    return None


def _exchange_label(universe: str, custom_source_universe: str | None = None) -> str:
    src = (custom_source_universe or universe or "").strip().lower()
    if src in _EXCHANGE_LABELS:
        return _EXCHANGE_LABELS[src]
    raw = (custom_source_universe or universe or "").strip()
    return raw.upper() if raw else "—"


def _timeframe_label(timeframe: str | None) -> str:
    key = normalize_schedule_type(timeframe or "")
    row = TIMEFRAME_LEVEL_BENCHMARKS.get(key)
    if row:
        return str(row["label"])
    minutes = re.fullmatch(r"(\d+)m", key)
    if minutes:
        return f"{minutes.group(1)} dakika"
    hours = re.fullmatch(r"(\d+)h", key)
    if hours:
        n = int(hours.group(1))
        return "1 saat" if n == 1 else f"{n} saat"
    return (timeframe or "").strip() or "—"


def _bar_label_from_signals(signals: dict | None, timeframe: str | None = None) -> str | None:
    sig = signals if isinstance(signals, dict) else {}
    label = str(sig.get("bar_label") or "").strip()
    if label:
        return label
    raw = sig.get("bar_time")
    if not raw:
        return None
    from app.services.bar_close import format_bar_label

    return format_bar_label(raw, timeframe)


def compute_signal_levels(
    price: float,
    direction: str,
    signals: dict | None = None,
) -> tuple[float | None, float, float]:
    """(giriş, kâr al, stop) exactly as the Telegram card shows them.

    Giriş is only set when the engine supplied fib levels; otherwise TP/SL fall
    back to fixed percentages around ``price``.
    """
    yon = "SAT" if str(direction).strip().upper() == "SAT" else "AL"
    giris = _signal_level(signals, "fib_entry")
    fib_tp = _signal_level(signals, "fib_target")
    fib_sl = _signal_level(signals, "fib_stop")
    if giris is not None and fib_tp is not None and fib_sl is not None:
        return giris, fib_tp, fib_sl
    if yon == "AL":
        return giris, price * (1 + _VIOP_TP_PCT), price * (1 - _VIOP_SL_PCT)
    return giris, price * (1 - _VIOP_TP_PCT), price * (1 + _VIOP_SL_PCT)


def format_signal_telegram_card(
    symbol: str,
    price: float,
    direction: str,
    *,
    market: str = "viop",
    exchange: str | None = None,
    timeframe: str | None = None,
    bar_label: str | None = None,
    scan_name: str | None = None,
    signals: dict | None = None,
    success_pct: float | str | None = None,
    include_success_pct: bool = False,
    trade_count: float | str | None = None,
    rr: float | str | None = None,
) -> str:
    yon = "SAT" if str(direction).strip().upper() == "SAT" else "AL"
    giris, tp, sl = compute_signal_levels(price, yon, signals)
    if market == "bist":
        contract = clean_bist_symbol(symbol)
        if contract.startswith("BIST:"):
            contract = contract.split(":", 1)[1]
    elif market == "viop":
        contract = to_viop_continuous_symbol(symbol)
    elif market == "binance":
        contract = to_binance_pair(symbol) or str(symbol).strip().upper()
    elif market == "fx":
        contract = clean_fx_symbol(symbol)
    else:
        contract = clean_us_symbol(symbol)
    digits = _fx_digits(contract) if market == "fx" else 2
    lines = []
    if exchange:
        lines.append(f"Borsa\t: {exchange}")
    lines.append(f"Kontrat\t: {contract}")
    lines.append(f"Yön\t\t: {yon}")
    if timeframe:
        lines.append(f"Zaman dilimi\t: {_timeframe_label(timeframe)}")
    scan = (scan_name or "").strip()
    if scan:
        lines.append(f"Tarama\t: {scan}")
    if include_success_pct:
        from app.services.alarm_service import (
            format_rr_label,
            format_success_pct_label,
            format_trade_count_label,
        )

        lines.append(f"Başarı\t: {format_success_pct_label(success_pct)}")
        lines.append(f"İşlem\t: {format_trade_count_label(trade_count)}")
        lines.append(f"R/R\t: {format_rr_label(rr)}")
    if bar_label:
        lines.append(f"Bar\t\t: {bar_label}")
    lines.append(f"Fiyat\t: {_tr_price(price, digits)}")
    if giris is not None:
        lines.append(f"Giriş\t: {_tr_price(giris, digits)}")
    lines.extend(
        [
            f"Kar AL\t: {_tr_price(tp, digits)}",
            f"Stop\t\t: {_tr_price(sl, digits)}",
        ]
    )
    return "\n".join(lines)


def format_viop_telegram_card(symbol: str, price: float, direction: str) -> str:
    return format_signal_telegram_card(symbol, price, direction, market="viop")


_NOTICE_NOTES = {
    "same": "Açık pozisyon aynı yönde. Bu sinyal pozisyon açmaz.",
    "blocked": "Açık pozisyon ters yönde, reverse kapalı. Bu sinyal pozisyon açmaz.",
}


def format_viop_notice_card(
    symbol: str,
    price: float,
    direction: str,
    *,
    reason: str,
    timeframe: str | None = None,
    bar_label: str | None = None,
    scan_name: str | None = None,
) -> str:
    """Short Telegram note for a signal that does not open a position."""
    yon = "SAT" if str(direction).strip().upper() == "SAT" else "AL"
    lines = [
        "Bildirim",
        f"Kontrat\t: {to_viop_continuous_symbol(symbol)}",
        f"Yön\t\t: {yon}",
    ]
    if timeframe:
        lines.append(f"Zaman dilimi\t: {_timeframe_label(timeframe)}")
    scan = (scan_name or "").strip()
    if scan:
        lines.append(f"Tarama\t: {scan}")
    if bar_label:
        lines.append(f"Bar\t\t: {bar_label}")
    lines.append(f"Fiyat\t: {_tr_price(price, 2)}")
    lines.append(f"Not\t\t: {_NOTICE_NOTES.get(reason, _NOTICE_NOTES['same'])}")
    return "\n".join(lines)


def send_telegram_viop_notice(
    *,
    symbol: str,
    price: float,
    direction: str,
    reason: str,
    timeframe: str | None = None,
    scan_name: str | None = None,
    signals: dict | None = None,
    extra_chat_ids: str | None = None,
    bot_token: str | None = None,
) -> int:
    """Send one notice card. Returns how many chats received it."""
    bot_token, extra_chat_ids = merge_telegram_credentials(bot_token, extra_chat_ids)
    chats = _resolve_chats(extra_chat_ids, bot_token)
    card = format_viop_notice_card(
        symbol,
        price,
        direction,
        reason=reason,
        timeframe=timeframe,
        bar_label=_bar_label_from_signals(signals, timeframe),
        scan_name=scan_name,
    )
    sent = 0
    for chat_id in chats:
        send_telegram_text(chat_id, card, parse_mode=None, bot_token=bot_token)
        sent += 1
    logger.info("Telegram notice sent to %d chat(s): %s %s (%s)", sent, symbol, direction, reason)
    return sent


def _signal_cards(
    results: list[dict] | None,
    *,
    market: str,
    exchange: str | None = None,
    timeframe: str | None = None,
    scan_name: str | None = None,
    success_pct: float | str | None = None,
    include_success_pct: bool = False,
    trade_count: float | str | None = None,
    rr: float | str | None = None,
) -> list[str]:
    cards: list[str] = []
    for row in results or []:
        try:
            price = float(row.get("price"))
        except (TypeError, ValueError):
            continue
        if price != price or price <= 0:
            continue
        symbol = str(row.get("symbol") or "").strip()
        if not symbol:
            continue
        signals = row.get("signals") if isinstance(row.get("signals"), dict) else {}
        direction = _signal_direction(signals)
        if direction is None:
            continue
        cards.append(
            format_signal_telegram_card(
                symbol,
                price,
                direction,
                market=market,
                exchange=exchange,
                timeframe=timeframe,
                bar_label=_bar_label_from_signals(signals, timeframe),
                scan_name=scan_name,
                signals=signals,
                success_pct=success_pct,
                include_success_pct=include_success_pct,
                trade_count=trade_count,
                rr=rr,
            )
        )
    return cards


def format_signal_cards(
    results: list[dict] | None,
    *,
    universe: str,
    timeframe: str | None = None,
    custom_source_universe: str | None = None,
    scan_name: str | None = None,
    success_pct: float | str | None = None,
    include_success_pct: bool = False,
    trade_count: float | str | None = None,
    rr: float | str | None = None,
) -> list[str]:
    """Same card text for Telegram and email."""
    market = _card_market(universe, custom_source_universe, results)
    exchange = _exchange_label(universe, custom_source_universe)
    return _signal_cards(
        results,
        market=market,
        exchange=exchange,
        timeframe=timeframe,
        scan_name=scan_name,
        success_pct=success_pct,
        include_success_pct=include_success_pct,
        trade_count=trade_count,
        rr=rr,
    )


def _is_viop_scan(
    universe: str,
    custom_source_universe: str | None,
    results: list[dict] | None = None,
) -> bool:
    if is_viop_universe(universe) or is_viop_universe(custom_source_universe or ""):
        return True
    if is_bist_universe(universe) or is_bist_universe(custom_source_universe or ""):
        return False
    return any(
        clean_viop_symbol(str(row.get("symbol") or "")).startswith("F_")
        for row in (results or [])
    )


def _is_bist_scan(universe: str, custom_source_universe: str | None) -> bool:
    return is_bist_universe(universe) or is_bist_universe(custom_source_universe or "")


def _card_market(
    universe: str,
    custom_source_universe: str | None,
    results: list[dict] | None = None,
) -> str:
    src = custom_source_universe or universe
    if _is_viop_scan(universe, custom_source_universe, results):
        return "viop"
    if _is_bist_scan(universe, custom_source_universe):
        return "bist"
    if is_binance_universe(src):
        return "binance"
    if is_fx_universe(src):
        return "fx"
    return "us"


def _resolve_chats(extra_chat_ids: str | None, bot_token: str | None = None) -> list[str]:
    override = parse_chat_ids(extra_chat_ids)
    scan_token = _normalize_telegram_bot_token(bot_token or "")
    default_chats = parse_chat_ids(TELEGRAM_CHAT_ID)
    if override and not scan_token:
        if set(override) != set(default_chats):
            raise RuntimeError(
                "Bu taramanın chat id’si .env grubundan farklı. "
                "Aynı forma o grubun bot token’ını yazıp Kaydet’e basın; "
                "yalnızca «Telegram dene» yetmez."
            )
    if not _bot_token(bot_token):
        raise RuntimeError(
            "Telegram yapılandırılmamış. .env veya taramaya bot token ekleyin."
        )
    chats = override or default_chats
    if not chats:
        raise RuntimeError(
            "Telegram chat id yok. Taramadaki Telegram alanını veya .env TELEGRAM_CHAT_ID değerini doldurun."
        )
    return chats


def send_telegram_scan_result(
    *,
    name: str,
    universe: str,
    timeframe: str,
    match_count: int,
    tv_list_text: str,
    extra_chat_ids: str | None = None,
    filename: str = "tradingview_list.txt",
    results: list[dict] | None = None,
    custom_source_universe: str | None = None,
    bot_token: str | None = None,
    success_pct: float | str | None = None,
    include_success_pct: bool = False,
    trade_count: float | str | None = None,
    rr: float | str | None = None,
) -> int:
    """One Telegram card per match; no file, no title. Skip if empty."""
    bot_token, extra_chat_ids = merge_telegram_credentials(bot_token, extra_chat_ids)
    chats = _resolve_chats(extra_chat_ids, bot_token)
    market = _card_market(universe, custom_source_universe, results)
    exchange = _exchange_label(universe, custom_source_universe)
    cards = _signal_cards(
        results,
        market=market,
        exchange=exchange,
        timeframe=timeframe,
        scan_name=name,
        success_pct=success_pct,
        include_success_pct=include_success_pct,
        trade_count=trade_count,
        rr=rr,
    )
    if not cards:
        if results or match_count > 0:
            raise RuntimeError(
                "Telegram kartı üretilemedi (sonuçta fiyat yok). "
                "E-posta gitmiş olabilir; Telegram atlandı."
            )
        logger.info("Telegram skipped: no matches")
        return 0
    sent = 0
    for chat_id in chats:
        for card in cards:
            send_telegram_text(chat_id, card, parse_mode=None, bot_token=bot_token)
            sent += 1
    logger.info("Telegram sent %d card(s) to %d chat(s)", len(cards), len(chats))
    return sent
