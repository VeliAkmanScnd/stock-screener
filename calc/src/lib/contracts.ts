export type ContractCurrency = "TL" | "USD";
export type ContractGroup = "pay" | "endeks" | "doviz" | "emtia";

export type Contract = {
  ticker: string;
  name: string;
  margin: number;
  price: number;
  leverage: number;
  multiplier: number;
  currency: ContractCurrency;
  group: ContractGroup;
};

export const GROUP_LABELS: Record<ContractGroup, string> = {
  pay: "Pay",
  endeks: "Endeks",
  doviz: "Döviz",
  emtia: "Emtia",
};

export const GROUP_ORDER: ContractGroup[] = ["endeks", "doviz", "emtia", "pay"];

const PAY: [string, string, number, number, number][] = [
  ["AEFES", "Anadolu Efes", 332, 16.15, 4.86],
  ["AKBNK", "Akbank", 1373, 62.99, 4.59],
  ["AKSEN", "Aksa Enerji", 1708, 67.8, 3.97],
  ["ALARK", "Alarko Holding", 1840, 111.95, 6.08],
  ["ARCLK", "Arçelik", 1303, 63.96, 4.91],
  ["ASELS", "Aselsan", 7599, 356.05, 4.69],
  ["ASTOR", "Astor Enerji", 7145, 160.8, 2.25],
  ["BIMAS", "BİM", 6621, 393.65, 5.95],
  ["BRSAN", "Borusan", 15591, 709, 4.55],
  ["CIMSA", "Çimsa", 699, 40.05, 5.73],
  ["DOAS", "Doğuş Otomotiv", 2734, 119, 4.35],
  ["DOHOL", "Doğan Holding", 331, 15.78, 4.77],
  ["EKGYO", "Emlak Konut GYO", 403, 17.03, 4.23],
  ["ENKAI", "Enka İnşaat", 1416, 81.55, 5.76],
  ["ENJSA", "Enerjisa Enerji", 2077, 112.1, 5.4],
  ["EREGL", "Ereğli Demir Çelik", 662, 32.58, 4.92],
  ["FROTO", "Ford Otosan", 1329, 72.68, 5.47],
  ["GARAN", "Garanti BBVA", 2403, 147.05, 6.12],
  ["GUBRF", "Gübre Fabrikaları", 8326, 304.3, 3.65],
  ["HALKB", "Halkbank", 1132, 39.07, 3.45],
  ["HEKTS", "Hektaş", 50, 1.57, 3.14],
  ["ISCTR", "İş Bankası (C)", 224, 12.54, 5.6],
  ["KCHOL", "Koç Holding", 3452, 203.2, 5.89],
  ["TRMET", "TRMET", 2903, 107.1, 3.69],
  ["TRALT", "TRALT", 1093, 37.05, 3.39],
  ["KRDMD", "Kardemir (D)", 747, 38.68, 5.18],
  ["MGROS", "Migros", 8925, 436.6, 4.89],
  ["ODAS", "Odaş Elektrik", 136, 4.13, 3.04],
  ["OYAKC", "OYAK Çimento", 374, 18.97, 5.07],
  ["PETKM", "Petkim", 379, 16.12, 4.25],
  ["PGSUS", "Pegasus", 2711, 161.7, 5.96],
  ["SAHOL", "Sabancı Holding", 1435, 79.02, 5.51],
  ["SASA", "Sasa Polyester", 42, 1.49, 3.55],
  ["SISE", "Şişecam", 640, 33.47, 5.23],
  ["SOKM", "Şok Marketler", 984, 40.3, 4.1],
  ["TAVHL", "TAV Havalimanları", 5217, 308, 5.9],
  ["TCELL", "Turkcell", 1692, 90.68, 5.36],
  ["THYAO", "Türk Hava Yolları", 4875, 335.45, 6.88],
  ["TKFEN", "Tekfen Holding", 5326, 200.2, 3.76],
  ["TOASO", "Tofaş", 5070, 268.75, 5.3],
  ["TSKB", "TSKB", 178, 9.84, 5.53],
  ["TTKOM", "Türk Telekom", 957, 49.2, 5.14],
  ["TUPRS", "Tüpraş", 7019, 352.3, 5.02],
  ["ULKER", "Ülker", 1482, 67.2, 4.53],
  ["VAKBN", "VakıfBank", 615, 31.44, 5.11],
  ["VESTL", "Vestel", 452, 12.78, 2.83],
  ["YKBNK", "Yapı Kredi", 732, 34.85, 4.76],
];

export const STATIC_CONTRACTS: Contract[] = [
  { ticker: "BIST30", name: "BIST 30", margin: 20220, price: 14903, leverage: 7.37, multiplier: 10, currency: "TL", group: "endeks" },
  { ticker: "XLBNK", name: "BIST Banka", margin: 25359, price: 14533, leverage: 5.73, multiplier: 10, currency: "TL", group: "endeks" },
  { ticker: "X10XB", name: "BIST 10 Banka", margin: 27482, price: 17671, leverage: 6.43, multiplier: 10, currency: "TL", group: "endeks" },
  { ticker: "EURTRY", name: "EUR/TRY", margin: 8732, price: 60.07, leverage: 6.88, multiplier: 1000, currency: "TL", group: "doviz" },
  { ticker: "USDTRY", name: "USD/TRY", margin: 8251, price: 53.41, leverage: 6.47, multiplier: 1000, currency: "TL", group: "doviz" },
  { ticker: "CNHTRY", name: "CNH/TRY", margin: 10121, price: 7.62, leverage: 7.53, multiplier: 10000, currency: "TL", group: "doviz" },
  { ticker: "RUBTRY", name: "RUB/TRY", margin: 12879, price: 0.63, leverage: 4.89, multiplier: 100000, currency: "TL", group: "doviz" },
  { ticker: "EURUSD", name: "EUR/USD", margin: 70, price: 1.1, leverage: 15.66, multiplier: 1000, currency: "USD", group: "doviz" },
  { ticker: "GBPUSD", name: "GBP/USD", margin: 83, price: 1.31, leverage: 15.76, multiplier: 1000, currency: "USD", group: "doviz" },
  { ticker: "XAUUSD", name: "Altın (USD)", margin: 522, price: 3683.9, leverage: 7.06, multiplier: 1, currency: "USD", group: "emtia" },
  { ticker: "XAGUSD", name: "Gümüş (USD)", margin: 161, price: 44.08, leverage: 2.74, multiplier: 10, currency: "USD", group: "emtia" },
  { ticker: "XAUTRY", name: "Altın (TL)", margin: 1177, price: 6466.1, leverage: 5.49, multiplier: 1, currency: "TL", group: "emtia" },
  { ticker: "XPDUSD", name: "Paladyum", margin: 311, price: 936, leverage: 3.01, multiplier: 1, currency: "USD", group: "emtia" },
  { ticker: "XPTUSD", name: "Platin", margin: 385, price: 1379.9, leverage: 3.58, multiplier: 1, currency: "USD", group: "emtia" },
  ...PAY.map(([ticker, name, margin, price, leverage]) => ({
    ticker,
    name,
    margin,
    price,
    leverage,
    multiplier: 100,
    currency: "TL" as const,
    group: "pay" as const,
  })),
];

/** Fallback alias — prefer getContracts() so daily API overlays apply. */
export const CONTRACTS: Contract[] = STATIC_CONTRACTS;

let liveContracts: Contract[] | null = null;
let contractsUpdatedAt: string | null = null;
const listeners = new Set<() => void>();

function notifyContracts() {
  for (const listener of listeners) listener();
}

export function getContracts(): Contract[] {
  return liveContracts ?? STATIC_CONTRACTS;
}

export function getContractsUpdatedAt(): string | null {
  return contractsUpdatedAt;
}

export function subscribeContracts(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setLiveContracts(
  next: Contract[],
  updatedAt?: string | null,
): void {
  if (!next.length) return;
  liveContracts = next;
  contractsUpdatedAt = updatedAt ?? contractsUpdatedAt;
  notifyContracts();
}

export function usdTryRate(): number {
  return getContracts().find((c) => c.ticker === "USDTRY")?.price ?? 56.89;
}

export function marginTl(contract: Contract, fx = usdTryRate()): number {
  return contract.currency === "USD" ? contract.margin * fx : contract.margin;
}

export function notionalTl(
  lots: number,
  contract: Contract,
  fx = usdTryRate(),
): number {
  const native = lots * contract.price * contract.multiplier;
  return contract.currency === "USD" ? native * fx : native;
}

export function unitLabel(contract: Contract): string {
  if (contract.group === "pay") return `${contract.multiplier} pay`;
  if (contract.group === "endeks") return `çarpan ${contract.multiplier}`;
  if (contract.group === "doviz") return `çarpan ${contract.multiplier}`;
  return `çarpan ${contract.multiplier}`;
}

export function findContract(ticker: string): Contract | undefined {
  return getContracts().find((c) => c.ticker === ticker);
}

export function contractsInGroup(group?: ContractGroup | "all"): Contract[] {
  const all = getContracts();
  if (!group || group === "all") return all;
  return all.filter((c) => c.group === group);
}

export function searchContracts(
  query: string,
  group?: ContractGroup | "all",
): Contract[] {
  const pool = contractsInGroup(group);
  const q = query.trim().toLocaleLowerCase("tr-TR");
  if (!q) return pool;
  return pool.filter((c) => {
    return (
      c.ticker.toLocaleLowerCase("tr-TR").includes(q) ||
      c.name.toLocaleLowerCase("tr-TR").includes(q) ||
      GROUP_LABELS[c.group].toLocaleLowerCase("tr-TR").includes(q)
    );
  });
}
