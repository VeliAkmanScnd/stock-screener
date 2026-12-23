"use client";

import { DownloadIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { MarketExchange } from "@/lib/screener";
import { downloadTradingViewWatchlist } from "@/lib/tv-watchlist";

type TvDownloadButtonProps = {
  tickers: string[];
  exchange: MarketExchange;
};

export function TvDownloadButton({ tickers, exchange }: TvDownloadButtonProps) {
  const disabled = tickers.length === 0;
  return (
    <Button
      type="button"
      size="xs"
      variant="outline"
      disabled={disabled}
      className="border-gain/40 text-gain hover:bg-gain-muted hover:text-gain"
      title="Tabloda görünen hisseleri TradingView izleme listesi (.txt) olarak indir"
      onClick={() => {
        downloadTradingViewWatchlist(tickers, exchange);
      }}
    >
      <DownloadIcon />
      TradingView indir
    </Button>
  );
}
