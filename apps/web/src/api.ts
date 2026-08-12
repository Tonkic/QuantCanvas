import type {
  BacktestResult, BacktestSettings, Bar, BrokerOrder, CreateHistoryDownload,
  CreatePaperRun, HistoryDataset, HistoryDownloadJob, MarketSnapshot, PaperRun, StrategyDescriptor,
  SubmitBrokerOrder, SymbolName, Timeframe,
} from "./types";

export async function parse<T>(response: Response): Promise<T> {
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload?.detail;
    const message = Array.isArray(detail) ? detail.map((item) => item.msg).join("，") : detail;
    throw new Error(message || `请求失败 (${response.status})`);
  }
  return payload as T;
}

function csrfToken(): string {
  const item = document.cookie.split("; ").find((value) => value.startsWith("qc_csrf="));
  return item ? decodeURIComponent(item.split("=").slice(1).join("=")) : "";
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) headers.set("X-CSRF-Token", csrfToken());
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  return parse<T>(await fetch(path, { ...init, headers, credentials: "include" }));
}

export const paperApi = {
  runs: () => apiRequest<PaperRun[]>("/api/paper/runs"),
  create: (payload: CreatePaperRun) => apiRequest<PaperRun>("/api/paper/runs", { method: "POST", body: JSON.stringify(payload) }),
  start: (runId: number) => apiRequest<PaperRun>(`/api/paper/runs/${runId}/start`, { method: "POST" }),
  stop: (runId: number) => apiRequest<PaperRun>(`/api/paper/runs/${runId}/stop`, { method: "POST" }),
  advance: (runId: number, bars: Bar[]) => apiRequest<{ accepted_bars: number; run: PaperRun }>(`/api/paper/runs/${runId}/advance`, { method: "POST", body: JSON.stringify({ bars }) }),
};

export const brokerApi = {
  orders: () => apiRequest<BrokerOrder[]>("/api/broker/orders"),
  submit: (payload: SubmitBrokerOrder) => apiRequest<BrokerOrder>("/api/broker/orders", { method: "POST", body: JSON.stringify(payload) }),
  reconcile: (orderId: string) => apiRequest<BrokerOrder>(`/api/broker/orders/${encodeURIComponent(orderId)}/reconcile`, { method: "POST" }),
};

export const historyApi = {
  jobs: () => apiRequest<HistoryDownloadJob[]>("/api/history/downloads"),
  create: (payload: CreateHistoryDownload) => apiRequest<HistoryDownloadJob>("/api/history/downloads", {
    method: "POST", body: JSON.stringify(payload),
  }),
  cancel: (jobId: string) => apiRequest<HistoryDownloadJob>(
    `/api/history/downloads/${encodeURIComponent(jobId)}/cancel`, { method: "POST" },
  ),
  remove: (jobId: string) => apiRequest<void>(
    `/api/history/downloads/${encodeURIComponent(jobId)}`, { method: "DELETE" },
  ),
  bars: (jobId: string) => apiRequest<HistoryDataset>(
    `/api/history/downloads/${encodeURIComponent(jobId)}/bars?limit=2000`,
  ),
};

export type MarketExchange = { id: string; name: string };
export type MarketCatalogue = {
  exchange: string;
  name: string;
  symbols: string[];
  timeframes: string[];
};

export async function fetchMarketExchanges(): Promise<MarketExchange[]> {
  return (await apiRequest<{ exchanges: MarketExchange[] }>("/api/market/exchanges")).exchanges;
}

export async function fetchMarketCatalogue(exchange: string): Promise<MarketCatalogue> {
  return apiRequest<MarketCatalogue>(
    `/api/market/exchanges/${encodeURIComponent(exchange)}/catalogue`,
  );
}

export async function fetchMarket(exchange: string, symbol: SymbolName, timeframe: Timeframe, signal?: AbortSignal): Promise<MarketSnapshot> {
  const query = new URLSearchParams({ exchange, symbol, timeframe, limit: "240", _: String(Date.now()) });
  return apiRequest<MarketSnapshot>(`/api/market/snapshot?${query}`, { signal, cache: "no-store" });
}

export async function fetchStrategies(): Promise<StrategyDescriptor[]> {
  return (await apiRequest<{ strategies: StrategyDescriptor[] }>("/api/strategies")).strategies;
}

export async function runBacktest(strategyId: string, bars: Bar[], strategyConfig: Record<string, number | boolean | string>, settings: BacktestSettings): Promise<BacktestResult> {
  return apiRequest<BacktestResult>(`/api/backtests/${encodeURIComponent(strategyId)}`, {
    method: "POST",
    body: JSON.stringify({ bars, strategy_config: strategyConfig, ...settings }),
  });
}
