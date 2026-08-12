import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchMarket,
  fetchMarketCatalogue,
  fetchMarketExchanges,
  fetchStrategies,
  paperApi,
  type MarketCatalogue,
  type MarketExchange,
} from "./api";
import PageHeader, { type Page } from "./PageHeader";
import StrategyConfigFields from "./StrategyConfigFields";
import type {
  BacktestSettings,
  PaperRun,
  PaperDraft,
  StrategyDescriptor,
  SymbolName,
  Timeframe,
  User,
} from "./types";

const money = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const defaults: BacktestSettings = {
  initial_cash: 100_000,
  fee_rate: 0.001,
  slippage_rate: 0.0005,
  risk_fraction: 0.01,
  max_position_fraction: 1,
};

export default function PaperPage({
  user,
  draft,
  onDraftConsumed,
  onNavigate,
  onLogout,
}: {
  user: User;
  draft: PaperDraft | null;
  onDraftConsumed: () => void;
  onNavigate: (page: Page) => void;
  onLogout: () => void;
}) {
  const [runs, setRuns] = useState<PaperRun[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [strategies, setStrategies] = useState<StrategyDescriptor[]>([]);
  const [name, setName] = useState("BTC paper bot");
  const [symbol, setSymbol] = useState<SymbolName>("BTC/USDT");
  const [timeframe, setTimeframe] = useState<Timeframe>("1m");
  const [marketExchange, setMarketExchange] = useState("binanceus");
  const [marketExchanges, setMarketExchanges] = useState<MarketExchange[]>([]);
  const [marketCatalogue, setMarketCatalogue] = useState<MarketCatalogue | null>(null);
  const [symbolFilter, setSymbolFilter] = useState("");
  const [strategyId, setStrategyId] = useState("sma-cross");
  const [strategyConfig, setStrategyConfig] = useState<
    Record<string, number | boolean | string>
  >({});
  const [settings, setSettings] = useState(defaults);
  const [busy, setBusy] = useState(false);
  const [autoSync, setAutoSync] = useState(true);
  const syncing = useRef(false);
  const catalogueRequestId = useRef(0);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const selected = runs.find((item) => item.id === selectedId) ?? null;

  useEffect(() => {
    void Promise.all([paperApi.runs(), fetchStrategies(), fetchMarketExchanges()])
      .then(([savedRuns, catalogue, availableExchanges]) => {
        setRuns(savedRuns);
        setMarketExchanges(availableExchanges);
        setSelectedId(savedRuns[0]?.id ?? null);
        setStrategies(catalogue);
        const first = catalogue[0];
        const requested = draft
          ? catalogue.find((item) => item.id === draft.strategy_id)
          : null;
        const initial = requested ?? first;
        if (initial) {
          setStrategyId(initial.id);
          setStrategyConfig(
            draft && requested
              ? draft.strategy_config
              : Object.fromEntries(
                  initial.parameters.map((item) => [item.name, item.default]),
                ),
          );
        }
        if (draft) {
          setName(draft.name);
          setMarketExchange(draft.market_exchange);
          setSymbol(draft.symbol);
          setTimeframe(draft.timeframe);
          setSettings({
            initial_cash: draft.initial_cash,
            fee_rate: draft.fee_rate,
            slippage_rate: draft.slippage_rate,
            risk_fraction: draft.risk_fraction,
            max_position_fraction: draft.max_position_fraction,
          });
          setMessage(
            `已带入回测策略与执行参数（${draft.research_source}，${draft.research_bars_count} 根 K 线）。` +
            "历史 K 线不会复制到 Paper 账本；创建并启动后，将从所选交易所的最新闭合 K 线独立预热和同步。",
          );
          onDraftConsumed();
        }
      })
      .catch((reason: Error) => setError(reason.message));
  }, []);

  useEffect(() => {
    const currentRequest = ++catalogueRequestId.current;
    setMarketCatalogue(null);
    setSymbolFilter("");
    fetchMarketCatalogue(marketExchange)
      .then((catalogue) => {
        if (currentRequest !== catalogueRequestId.current) return;
        setMarketCatalogue(catalogue);
        setSymbol((current) =>
          catalogue.symbols.includes(current) ? current : (catalogue.symbols[0] ?? ""),
        );
        setTimeframe((current) =>
          catalogue.timeframes.includes(current)
            ? current
            : (catalogue.timeframes[0] ?? ""),
        );
      })
      .catch((reason) => {
        if (currentRequest === catalogueRequestId.current) {
          setError(reason instanceof Error ? reason.message : "市场目录读取失败");
        }
      });
  }, [marketExchange]);

  const totals = useMemo(
    () => ({ orders: selected?.orders.length ?? 0, fills: selected?.fills.length ?? 0 }),
    [selected],
  );
  const visibleSymbols = useMemo(() => {
    const needle = symbolFilter.trim().toUpperCase();
    const values = marketCatalogue?.symbols ?? [];
    const matches = needle
      ? values.filter((item) => item.toUpperCase().includes(needle))
      : values;
    const limited = matches.slice(0, 200);
    return symbol && !limited.includes(symbol) ? [symbol, ...limited] : limited;
  }, [marketCatalogue, symbol, symbolFilter]);

  function replaceRun(run: PaperRun) {
    setRuns((current) => {
      const exists = current.some((item) => item.id === run.id);
      return exists
        ? current.map((item) => (item.id === run.id ? run : item))
        : [run, ...current];
    });
    setSelectedId(run.id);
  }

  async function act(action: () => Promise<PaperRun>) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      replaceRun(await action());
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  async function create(event: React.FormEvent) {
    event.preventDefault();
    await act(() =>
      paperApi.create({
        name,
        market_exchange: marketExchange,
        symbol,
        timeframe,
        strategy_id: strategyId,
        strategy_config: strategyConfig,
        ...settings,
      }),
    );
  }

  const syncMarket = useCallback(async (quiet = false) => {
    if (!selected) return;
    if (syncing.current) return;
    syncing.current = true;
    if (!quiet) {
      setBusy(true);
      setError("");
      setMessage("");
    }
    try {
      const snapshot = await fetchMarket(
        selected.market_exchange,
        selected.symbol,
        selected.timeframe,
      );
      const advanced = await paperApi.advance(selected.id, snapshot.bars);
      replaceRun(advanced.run);
      if (!quiet) setMessage(
        advanced.accepted_bars
          ? `已写入 ${advanced.accepted_bars} 根闭合 K 线并重算账户。`
          : "没有新的闭合 K 线，账本未改变。",
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "同步失败");
    } finally {
      syncing.current = false;
      if (!quiet) setBusy(false);
    }
  }, [selected]);

  useEffect(() => {
    if (!autoSync || selected?.status !== "running") return;
    const timer = window.setInterval(() => void syncMarket(true), 5_000);
    return () => window.clearInterval(timer);
  }, [autoSync, selected?.status, selected?.id, syncMarket]);

  function chooseStrategy(nextId: string) {
    const next = strategies.find((item) => item.id === nextId);
    if (!next) return;
    setStrategyId(nextId);
    setStrategyConfig(
      Object.fromEntries(next.parameters.map((item) => [item.name, item.default])),
    );
  }

  return (
    <main>
      <PageHeader active="paper" user={user} onNavigate={onNavigate} onLogout={onLogout} />
      <section className="paper-page">
        <div className="page-title">
          <h1>模拟交易账本</h1>
          <p>持久化闭合 K 线、订单、成交和持仓；不会连接交易所下单。</p>
        </div>
        {error && <div className="form-error">{error}</div>}
        {message && <div className="notice">{message}</div>}
        <div className="paper-layout">
          <form className="paper-create" onSubmit={create} noValidate>
            <h2>新建 Paper Bot</h2>
            <label>名称<input value={name} onChange={(event) => setName(event.target.value)} /></label>
            <label>交易所<select value={marketExchange} onChange={(event) => setMarketExchange(event.target.value)}>{(marketExchanges.length ? marketExchanges : [{ id: "binanceus", name: "Binance US" }]).map((item) => <option key={item.id} value={item.id}>{item.name} · {item.id}</option>)}</select></label>
            <label>搜索交易对<input value={symbolFilter} onChange={(event) => setSymbolFilter(event.target.value)} placeholder="BTC/USDT" /></label>
            <label>交易对<select value={symbol} onChange={(event) => setSymbol(event.target.value)}>{visibleSymbols.map((item) => <option key={item}>{item}</option>)}</select></label>
            <label>周期<select value={timeframe} onChange={(event) => setTimeframe(event.target.value)}>{(marketCatalogue?.timeframes ?? [timeframe]).map((item) => <option key={item}>{item}</option>)}</select></label>
            <StrategyConfigFields strategies={strategies} strategyId={strategyId} config={strategyConfig} onSelect={chooseStrategy} onChange={setStrategyConfig} />
            <label>初始资金<input type="number" min="1" value={settings.initial_cash} onChange={(event) => setSettings((current) => ({ ...current, initial_cash: Number(event.target.value) }))} /></label>
            <label>手续费率<input type="number" min="0" step="0.0001" value={settings.fee_rate} onChange={(event) => setSettings((current) => ({ ...current, fee_rate: Number(event.target.value) }))} /></label>
            <label>滑点率<input type="number" min="0" step="0.0001" value={settings.slippage_rate} onChange={(event) => setSettings((current) => ({ ...current, slippage_rate: Number(event.target.value) }))} /></label>
            <label>单笔风险<input type="number" min="0.001" step="0.001" value={settings.risk_fraction} onChange={(event) => setSettings((current) => ({ ...current, risk_fraction: Number(event.target.value) }))} /></label>
            <label>最大仓位/权益<input type="number" min="0.01" step="0.1" value={settings.max_position_fraction} onChange={(event) => setSettings((current) => ({ ...current, max_position_fraction: Number(event.target.value) }))} /></label>
            <button className="primary" disabled={busy || !marketCatalogue || !symbol || !timeframe}>创建实例</button>
          </form>
          <section className="paper-console">
            <div className="paper-run-list">
              {runs.map((run) => (
                <button type="button" className={run.id === selectedId ? "active" : ""} aria-pressed={run.id === selectedId} key={run.id} onClick={() => setSelectedId(run.id)}>
                  <b>{run.name}</b><small>{run.market_exchange} · {run.symbol} · {run.timeframe} · {run.strategy_id}</small><span className={`runtime-status ${run.status}`}>{run.status}</span>
                </button>
              ))}
              {!runs.length && <div className="empty-balances">尚未创建 Paper Bot</div>}
            </div>
            {selected ? (
              <>
                {selected.last_error && (
                  <div className="form-error paper-run-error">
                    <strong>该实例最近一次错误：</strong>{selected.last_error}
                  </div>
                )}
                <div className="paper-actions">
                  <h2>{selected.name}</h2>
                  <span className={`runtime-status ${selected.status}`}>{selected.status}</span>
                  <button className="primary" disabled={busy || selected.status === "running"} onClick={() => void act(() => paperApi.start(selected.id))}>启动</button>
                  <button className="ghost" disabled={busy || selected.status !== "running"} onClick={() => void syncMarket()}>立即同步</button>
                  <label className="paper-auto-sync"><input type="checkbox" checked={autoSync} onChange={(event) => setAutoSync(event.target.checked)} /> 每 5 秒自动同步闭合 K 线</label>
                  <button className="danger" disabled={busy || selected.status === "stopped"} onClick={() => void act(() => paperApi.stop(selected.id))}>停止</button>
                </div>
                <div className="metrics paper-metrics">
                  <Metric label="权益" value={`${money.format(selected.equity)} USDT`} />
                  <Metric label="现金" value={`${money.format(selected.cash)} USDT`} />
                  <Metric label="收益率" value={`${selected.return_pct.toFixed(2)}%`} />
                  <Metric label="持仓" value={selected.position.quantity.toFixed(6)} />
                  <Metric label="订单 / 成交" value={`${totals.orders} / ${totals.fills}`} />
                </div>
                <div className="paper-tables">
                  <LedgerTable title="订单" empty="暂无策略订单" rows={selected.orders.map((order) => [new Date(order.signal_timestamp).toLocaleString("zh-CN"), order.action, order.status, order.requested_quantity ?? "风险定仓", order.reason])} headers={["信号 K 线", "意图", "状态", "数量", "原因"]} />
                  <LedgerTable title="成交" empty="暂无模拟成交" rows={selected.fills.map((fill) => [new Date(fill.timestamp).toLocaleString("zh-CN"), fill.side, fill.quantity.toFixed(6), money.format(fill.price), fill.reason])} headers={["成交 K 线", "方向", "数量", "价格", "原因"]} />
                </div>
              </>
            ) : <div className="empty-report">先创建一个 Paper Bot。</div>}
          </section>
        </div>
      </section>
    </main>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div><small>{label}</small><strong>{value}</strong></div>;
}

function LedgerTable({ title, headers, rows, empty }: { title: string; headers: string[]; rows: (string | number)[][]; empty: string }) {
  return <section><h3>{title}</h3><div className="fills-table"><table><thead><tr>{headers.map((header) => <th key={header}>{header}</th>)}</tr></thead><tbody>{rows.length ? rows.map((row, index) => <tr key={index}>{row.map((cell, cellIndex) => <td key={cellIndex}>{cell}</td>)}</tr>) : <tr><td colSpan={headers.length}>{empty}</td></tr>}</tbody></table></div></section>;
}
