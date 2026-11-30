"use client";

import * as React from "react";
import { DownloadIcon } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupText,
} from "@/components/ui/input-group";
import { PlainInput } from "@/components/ui/plain-input";
import {
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  ColumnFilterHead,
  matchesColumnFilter,
  type ColumnFilter,
  type ColumnSort,
} from "@/components/column-filter-head";
import { LOT_TABLE_AMOUNT, lotTableRows, type LotTableRow } from "@/lib/calc";
import {
  GROUP_LABELS,
  GROUP_ORDER,
  type Contract,
  type ContractGroup,
} from "@/lib/contracts";
import {
  formatCurrencyAmount,
  formatLeverage,
  formatMoney,
  formatPrice,
  formatTL,
  parseTrNumber,
} from "@/lib/format";
import { cn } from "@/lib/utils";

function leverageClass(value: number) {
  if (value >= 6) return "text-gain";
  if (value >= 5) return "text-ticker";
  if (value >= 4) return "text-warn";
  return "text-loss";
}

function cellValue(row: LotTableRow, key: string): number | string | null {
  switch (key) {
    case "ticker":
      return row.contract.ticker;
    case "name":
      return row.contract.name;
    case "group":
      return GROUP_LABELS[row.contract.group];
    case "price":
      return row.contract.price;
    case "margin":
      return row.marginPerLotTl;
    case "leverage":
      return row.leverage;
    case "lots":
      return row.lots;
    case "used":
      return row.usedMargin;
    case "remaining":
      return row.remaining;
    case "notional":
      return row.notional;
    default:
      return null;
  }
}

function formatAmountLabel(amount: number): string {
  return `${new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 0 }).format(amount)} TL`;
}

export function LotTable({
  contracts,
  updatedAt,
}: {
  contracts: Contract[];
  updatedAt: string | null;
}) {
  const [amountInput, setAmountInput] = React.useState(
    formatMoney(LOT_TABLE_AMOUNT, 0),
  );
  const [groupFilter, setGroupFilter] = React.useState<ContractGroup | "all">(
    "all",
  );
  const [query, setQuery] = React.useState("");
  const [colSort, setColSort] = React.useState<ColumnSort | null>({
    key: "lots",
    dir: "desc",
  });
  const [colFilters, setColFilters] = React.useState<
    Record<string, ColumnFilter>
  >({});

  const parsed = parseTrNumber(amountInput);
  const amountError = amountInput.trim() !== "" && (parsed == null || parsed <= 0);
  const amount = parsed != null && parsed > 0 ? parsed : LOT_TABLE_AMOUNT;

  const rows = React.useMemo(() => {
    const q = query.trim().toLocaleLowerCase("tr-TR");
    const pool = contracts.filter((c) => {
      if (groupFilter !== "all" && c.group !== groupFilter) return false;
      if (!q) return true;
      return (
        c.ticker.toLocaleLowerCase("tr-TR").includes(q) ||
        c.name.toLocaleLowerCase("tr-TR").includes(q)
      );
    });
    return lotTableRows(amount, pool);
  }, [contracts, amount, groupFilter, query]);

  const textOptions = (key: "ticker" | "name" | "group") =>
    [...new Set(rows.map((row) => String(cellValue(row, key))))].sort((a, b) =>
      a.localeCompare(b, "tr"),
    );

  const visible = React.useMemo(() => {
    const matched = rows.filter((row) =>
      Object.entries(colFilters).every(([key, filter]) =>
        matchesColumnFilter(filter, cellValue(row, key)),
      ),
    );
    if (!colSort) return matched;
    return [...matched].sort((left, right) => {
      const a = cellValue(left, colSort.key);
      const b = cellValue(right, colSort.key);
      if (a == null && b == null) return 0;
      if (a == null) return 1;
      if (b == null) return -1;
      const cmp =
        typeof a === "number" && typeof b === "number"
          ? a - b
          : String(a).localeCompare(String(b), "tr");
      return colSort.dir === "asc" ? cmp : -cmp;
    });
  }, [rows, colFilters, colSort]);

  // Ekranda görünen satırlar ve sıra aynen Excel'e gider.
  const exportHref = `/api/viop-contracts/lots.xlsx?${new URLSearchParams({
    amount: String(amount),
    tickers: visible.map((row) => row.contract.ticker).join(","),
  }).toString()}`;

  function setColumnFilter(key: string, filter: ColumnFilter | null) {
    setColFilters((prev) => {
      const next = { ...prev };
      if (!filter) delete next[key];
      else next[key] = filter;
      return next;
    });
  }

  const head = (
    key: string,
    label: string,
    type: "number" | "text",
    className: string,
    align: "left" | "right" = "right",
  ) => (
    <ColumnFilterHead
      columnKey={key}
      label={label}
      type={type}
      align={type === "text" ? "left" : align}
      className={className}
      sort={colSort}
      filter={colFilters[key]}
      options={type === "text" ? textOptions(key as "ticker" | "name" | "group") : undefined}
      onSort={setColSort}
      onFilter={(filter) => setColumnFilter(key, filter)}
    />
  );

  return (
    <Card className="ring-ticker/20">
      <CardHeader className="border-b border-ticker/15">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <CardTitle className="text-ticker">
              {formatAmountLabel(amount)} ile alınabilir lot
            </CardTitle>
            <CardDescription>
              Her sözleşme için başlangıç teminatına göre alınabilecek en fazla
              lot. Teminat ve kaldıraç oranları{" "}
              <a
                className="text-foreground underline underline-offset-2"
                href="https://www.oyakyatirim.com.tr/viop/baslangic-teminatlari-kaldirac-oranlari"
                target="_blank"
                rel="noreferrer"
              >
                OYAK Yatırım
              </a>{" "}
              başlangıç teminatlarından, fiyatlar VİOP tahtasından alınır
              {updatedAt
                ? ` · ${new Date(updatedAt).toLocaleString("tr-TR", { timeZone: "Europe/Istanbul" })}`
                : ""}
              . USD teminatlı kontratlar USDTRY ile TL’ye çevrilir.
            </CardDescription>
          </div>
          <div className="flex flex-col gap-2 sm:items-end">
            <InputGroup className="h-9 sm:w-48">
              <PlainInput
                aria-label="Tutar"
                inputMode="decimal"
                value={amountInput}
                aria-invalid={amountError || undefined}
                onChange={(event) => setAmountInput(event.target.value)}
              />
              <InputGroupAddon align="inline-end">
                <InputGroupText>TL</InputGroupText>
              </InputGroupAddon>
            </InputGroup>
            <InputGroup className="h-9 sm:w-48">
              <PlainInput
                placeholder="Tabloda ara"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </InputGroup>
          </div>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <Button
            type="button"
            size="xs"
            variant={groupFilter === "all" ? "default" : "outline"}
            onClick={() => setGroupFilter("all")}
          >
            Tümü
          </Button>
          {GROUP_ORDER.map((group) => (
            <Button
              key={group}
              type="button"
              size="xs"
              variant={groupFilter === group ? "default" : "outline"}
              className={
                groupFilter === group
                  ? undefined
                  : "border-ticker/20 text-ticker hover:bg-ticker-muted"
              }
              onClick={() => setGroupFilter(group)}
            >
              {GROUP_LABELS[group]}
            </Button>
          ))}
          <a
            href={exportHref}
            download
            aria-disabled={visible.length === 0 || undefined}
            className={cn(
              buttonVariants({ variant: "outline", size: "xs" }),
              "ml-auto border-gain/40 text-gain hover:bg-gain-muted hover:text-gain",
              visible.length === 0 && "pointer-events-none opacity-50",
            )}
            title="Tabloda görünen satırları ve sırayı Excel olarak indir"
          >
            <DownloadIcon />
            Excel indir
          </a>
        </div>
        {amountError ? (
          <p className="text-xs text-destructive">
            Geçerli bir tutar girin; {formatAmountLabel(LOT_TABLE_AMOUNT)} ile
            hesaplandı.
          </p>
        ) : null}
      </CardHeader>
      <CardContent className="px-0">
        <Table className="min-w-[60rem]">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              {head("ticker", "Kod", "text", "text-ticker")}
              {head("name", "Dayanak varlık", "text", "text-muted-foreground")}
              {head("group", "Grup", "text", "text-ticker")}
              {head("price", "Fiyat", "number", "text-warn")}
              {head("margin", "Teminat / lot", "number", "text-muted-foreground")}
              {head("leverage", "Kaldıraç", "number", "text-gain")}
              {head("lots", "Alınabilir lot", "number", "text-ticker")}
              {head("used", "Kullanılan teminat", "number", "text-warn")}
              {head("remaining", "Kalan", "number", "text-muted-foreground")}
              {head("notional", "Sözleşme değeri", "number", "text-gain")}
            </TableRow>
          </TableHeader>
          <TableBody>
            {visible.length === 0 ? (
              <TableRow>
                <TableCell
                  colSpan={10}
                  className="py-8 text-center text-muted-foreground"
                >
                  Eşleşen sözleşme yok.
                </TableCell>
              </TableRow>
            ) : (
              visible.map((row) => {
                const { contract } = row;
                const usd = contract.currency === "USD";
                return (
                  <TableRow key={contract.ticker}>
                    <TableCell>
                      <span className="rounded bg-ticker-muted px-1.5 py-0.5 font-mono text-xs font-semibold tracking-wide text-ticker">
                        {contract.ticker}
                      </span>
                    </TableCell>
                    <TableCell>{contract.name}</TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {GROUP_LABELS[contract.group]}
                    </TableCell>
                    <TableCell className="text-right font-mono text-warn">
                      {formatPrice(contract.price)}
                    </TableCell>
                    <TableCell className="text-right font-mono text-muted-foreground">
                      {usd
                        ? `${formatCurrencyAmount(contract.margin, "USD", 0)} · ${formatTL(row.marginPerLotTl, 0)}`
                        : formatTL(row.marginPerLotTl, 0)}
                    </TableCell>
                    <TableCell
                      className={cn(
                        "text-right font-mono font-semibold",
                        leverageClass(row.leverage),
                      )}
                    >
                      {formatLeverage(row.leverage)}
                    </TableCell>
                    <TableCell
                      className={cn(
                        "text-right font-mono font-semibold",
                        row.lots > 0 ? "text-ticker" : "text-loss",
                      )}
                    >
                      {row.lots}
                    </TableCell>
                    <TableCell className="text-right font-mono text-warn">
                      {formatTL(row.usedMargin, 0)}
                    </TableCell>
                    <TableCell className="text-right font-mono text-muted-foreground">
                      {formatTL(row.remaining, 0)}
                    </TableCell>
                    <TableCell className="text-right font-mono text-gain">
                      {formatTL(row.notional, 0)}
                    </TableCell>
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}
