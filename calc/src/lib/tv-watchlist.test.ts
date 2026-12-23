import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildTradingViewWatchlist,
  toTradingViewSymbol,
} from "./tv-watchlist";

test("BIST tickers get BIST: prefix and drop .IS", () => {
  assert.equal(toTradingViewSymbol("THYAO", "bist"), "BIST:THYAO");
  assert.equal(toTradingViewSymbol("thyao.is", "bist"), "BIST:THYAO");
  assert.equal(toTradingViewSymbol("BIST:GARAN", "bist"), "BIST:GARAN");
});

test("US class shares use TradingView dots", () => {
  assert.equal(toTradingViewSymbol("AAPL", "nasdaq"), "NASDAQ:AAPL");
  assert.equal(toTradingViewSymbol("BRK-B", "nyse"), "NYSE:BRK.B");
});

test("watchlist keeps table order, unique, one symbol per line", () => {
  const text = buildTradingViewWatchlist(
    ["NVDA", "AAPL", "NVDA", ""],
    "nasdaq",
  );
  assert.equal(text, "NASDAQ:NVDA\nNASDAQ:AAPL\n");
});
