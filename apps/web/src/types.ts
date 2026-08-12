export type SymbolName = string;
export type Timeframe = string;

export type Bar = {
  symbol: string;
  timeframe: string;
  timestamp: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
};

export type Ticker = {
  last: number;
  change_pct_24h: number;
  high_24h: number;
  low_24h: number;
  volume_24h: number;
};

export type MarketSnapshot = {
  exchange: string;
  symbol: SymbolName;
  timeframe: Timeframe;
  source: string;
  fetched_at: string;
  ticker: Ticker;
  bars: Bar[];
};

export type BacktestSettings = {
  initial_cash: number;
  fee_rate: number;
  slippage_rate: number;
  risk_fraction: number;
  max_position_fraction: number;
};

export type StrategyParameter = {
  name: string;
  label: string;
  kind: "integer" | "number" | "boolean" | "choice";
  default: number | boolean | string;
  minimum?: number;
  maximum?: number;
  step?: number;
  description?: string;
  choices?: string[];
};

export type StrategyDescriptor = {
  id: string;
  name: string;
  description: string;
  version: string;
  parameters: StrategyParameter[];
  source: string;
  capabilities: string[];
};

export type StrategyAnnotation = {
  timestamp: number;
  kind:
    | "swing"
    | "bos"
    | "choch"
    | "liquidity-sweep"
    | "fvg"
    | "htf-bias"
    | "order-block"
    | "breaker"
    | "value-zone"
    | "volatility-squeeze"
    | "volume-breakout"
    | "pullback";
  direction: string;
  price: number;
  price_end: number | null;
  label: string;
};

export type Fill = {
  timestamp: number;
  symbol: string;
  side: "buy" | "sell";
  quantity: number;
  price: number;
  fee: number;
  reason: string;
};

export type EquityPoint = { timestamp: number; equity: number };

export type BacktestResult = {
  strategy_id: string;
  strategy_version: string;
  initial_cash: number;
  final_equity: number;
  return_pct: number;
  max_drawdown_pct: number;
  total_fees: number;
  fill_count: number;
  fills: Fill[];
  equity_curve: EquityPoint[];
  annotations: StrategyAnnotation[];
  execution_model: string;
};

export type PaperPosition = {
  symbol: string;
  quantity: number;
  average_price: number;
};

export type PaperOrder = {
  id: string;
  sequence: number;
  symbol: string;
  action: "enter_long" | "enter_short" | "exit";
  requested_quantity: number | null;
  stop_loss: number | null;
  take_profit: number | null;
  reason: string;
  status: "pending" | "filled" | "cancelled";
  signal_timestamp: number;
  fill_id: string | null;
};

export type PaperRun = {
  id: number;
  name: string;
  market_exchange: string;
  symbol: SymbolName;
  timeframe: Timeframe;
  strategy_id: string;
  strategy_version: string;
  strategy_config: Record<string, number | boolean | string>;
  status: "stopped" | "running" | "failed";
  last_error: string | null;
  initial_cash: number;
  cash: number;
  equity: number;
  return_pct: number;
  total_fees: number;
  last_bar_timestamp: number | null;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  stopped_at: string | null;
  position: PaperPosition;
  orders: PaperOrder[];
  fills: Fill[];
};

export type CreatePaperRun = {
  name: string;
  market_exchange: string;
  symbol: SymbolName;
  timeframe: Timeframe;
  strategy_id: string;
  strategy_config: Record<string, number | boolean | string>;
} & BacktestSettings;

export type PaperDraft = CreatePaperRun & {
  from_backtest: true;
  research_source: string;
  research_bars_count: number;
};

export type BrokerOrderStatus =
  | "prepared"
  | "open"
  | "partially_filled"
  | "filled"
  | "cancelled"
  | "rejected"
  | "uncertain";

export type BrokerAttempt = {
  attempt_no: number;
  status: string;
  exchange_order_id: string | null;
  error_class: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
};

export type BrokerOrder = {
  id: string;
  exchange: string;
  environment: string;
  symbol: string;
  side: "buy" | "sell";
  order_type: "market" | "limit";
  quantity: number;
  limit_price: number | null;
  time_in_force: "GTC" | "IOC" | "FOK" | null;
  reduce_only: boolean;
  client_order_id: string;
  exchange_order_id: string | null;
  status: BrokerOrderStatus;
  filled: number;
  remaining: number;
  average_price: number | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  attempts: BrokerAttempt[];
};

export type SubmitBrokerOrder = {
  idempotency_key: string;
  exchange: string;
  environment: string;
  symbol: string;
  side: "buy" | "sell";
  quantity: number;
  order_type: "market" | "limit";
  limit_price: number | null;
  time_in_force: "GTC" | "IOC" | "FOK" | null;
  reduce_only: boolean;
  confirmation: "SANDBOX";
};

export type User = {
  id: number;
  username: string;
  role: "admin" | "user";
  active: boolean;
  created_at: string;
  last_login_at: string | null;
};

export type ExchangeCredential = {
  exchange: ExchangeId;
  environment: string;
  api_key_hint: string;
  verified_at: string | null;
  verification_status: "unverified" | "verified" | "failed";
  verification_message: string | null;
  updated_at: string;
};

export type ExchangeId = string;
export type ExchangeCredentialField = {
  name: string;
  label: string;
  secret: boolean;
};
export type ExchangeEnvironment = { id: string; label: string };
export type ExchangeCatalogueItem = {
  id: ExchangeId;
  name: string;
  countries: string[];
  credentials: ExchangeCredentialField[];
  environments: ExchangeEnvironment[];
  supports_balances: boolean;
};
export type ExchangeBalance = {
  asset: string;
  free: number;
  locked: number;
  total: number;
};
export type ExchangeBalances = {
  exchange: ExchangeId;
  environment: string;
  balances: ExchangeBalance[];
};

export type StackHealth = {
  status: string;
  version: string;
  stack: Record<string, boolean>;
};
export type RuntimeInfo = {
  id: "hummingbot" | "vnpy";
  name: string;
  purpose: string;
  status: "unavailable" | "stopped" | "running" | "failed";
  available: boolean;
  configured: boolean;
  command_source: string | null;
  pid: number | null;
  started_at: string | null;
  last_error: string | null;
  health: "healthy" | "unhealthy" | "unknown";
  healthcheck_configured: boolean;
  last_probe_at: string | null;
};

export type HistoryDownloadStatus =
  | "queued"
  | "running"
  | "cancelling"
  | "cancelled"
  | "completed"
  | "failed";

export type HistoryDownloadJob = {
  id: string;
  exchange: string;
  symbol: string;
  timeframe: string;
  start_at: string;
  end_at: string;
  cursor_at: string | null;
  status: HistoryDownloadStatus;
  page_size: number;
  rows_downloaded: number;
  pages_downloaded: number;
  error_code: string | null;
  error_message: string | null;
  cancel_requested: boolean;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
};

export type CreateHistoryDownload = {
  exchange: string;
  symbol: string;
  timeframe: string;
  start: string;
  end: string;
  page_size: number;
};

export type HistoryDataset = {
  job_id: string;
  source: string;
  symbol: string;
  timeframe: string;
  start_at: string;
  end_at: string;
  bars: Bar[];
};
