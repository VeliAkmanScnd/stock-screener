import type { MarketExchange } from "./screener";

const TV_PREFIX: Record<MarketExchange, string> = {
  bist: "BIST",
  nasdaq: "NASDAQ",
  nyse: "NYSE",
};

/** Map a local ticker to TradingView EXCHANGE:SYMBOL (class shares use dots). */
export function toTradingViewSymbol(
  ticker: string,
  exchange: MarketExchange,
): string {
  let code = ticker.trim().toUpperCase();
  if (!code) return "";
  if (code.includes(":")) return code;
  if (exchange === "bist") {
    if (code.endsWith(".IS")) code = code.slice(0, -3);
    if (code.startsWith("BIST:")) return code;
  } else {
    // Yahoo BRK-B → TradingView BRK.B
    code = code.replace(/-/g, ".");
  }
  const prefix = TV_PREFIX[exchange];
  return prefix ? `${prefix}:${code}` : code;
}

/** One symbol per line — TradingView watchlist import format. Order preserved. */
export function buildTradingViewWatchlist(
  tickers: string[],
  exchange: MarketExchange,
): string {
  const seen = new Set<string>();
  const lines: string[] = [];
  for (const ticker of tickers) {
    const symbol = toTradingViewSymbol(ticker, exchange);
    if (!symbol || seen.has(symbol)) continue;
    seen.add(symbol);
    lines.push(symbol);
  }
  return lines.join("\n") + (lines.length ? "\n" : "");
}

export function tradingViewWatchlistFilename(exchange: MarketExchange): string {
  const day = new Date().toISOString().slice(0, 10);
  return `tradingview-${exchange}-${day}.txt`;
}

export function downloadTradingViewWatchlist(
  tickers: string[],
  exchange: MarketExchange,
): number {
  const text = buildTradingViewWatchlist(tickers, exchange);
  const count = text ? text.trim().split("\n").filter(Boolean).length : 0;
  if (count === 0 || typeof document === "undefined") return 0;
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = tradingViewWatchlistFilename(exchange);
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  return count;
}
