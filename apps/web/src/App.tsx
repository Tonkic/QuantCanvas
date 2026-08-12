import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchMarket,
  fetchMarketCatalogue,
  fetchMarketExchanges,
  fetchStrategies,
  runBacktest,
  type MarketCatalogue,
  type MarketExchange,
} from "./api";
import { EquityChart } from "./EquityChart";
import { KlineChart } from "./KlineChart";
import HistoryDownloadPanel from "./HistoryDownloadPanel";
import PageHeader, { type Page } from "./PageHeader";
import StrategyConfigFields from "./StrategyConfigFields";
import type {
  BacktestResult,
  HistoryDataset,
  MarketSnapshot,
  PaperDraft,
  BacktestSettings,
  StrategyDescriptor,
  SymbolName,
  Timeframe,
  User,
} from "./types";

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const comparisonColors = ["#6f8dff", "#27c8a0", "#f0b35a", "#e8759d", "#9b83f5", "#65b5e8", "#c9d45d"];
const initialSettings: BacktestSettings = {
  initial_cash: 100_000,
  fee_rate: 0.001,
  slippage_rate: 0.0005,
  risk_fraction: 0.01,
  max_position_fraction: 1,
};

type SavedMarketSelection = {
  exchange?: string;
  symbol?: SymbolName;
  timeframe?: Timeframe;
};

function savedMarketSelection(userId: number): SavedMarketSelection {
  try {
    return JSON.parse(localStorage.getItem(`quantcanvas.market.${userId}`) ?? "{}") as SavedMarketSelection;
  } catch {
    return {};
  }
}

export default function App({
  user,
  onNavigate,
  onOpenPaper,
  onLogout,
}: {
  user: User;
  onNavigate: (page: Page) => void;
  onOpenPaper: (draft: PaperDraft) => void;
  onLogout: () => void;
}) {
  const initialMarket = useMemo(() => savedMarketSelection(user.id), [user.id]);
  const [symbol, setSymbol] = useState<SymbolName>(initialMarket.symbol ?? "BTC/USDT");
  const [timeframe, setTimeframe] = useState<Timeframe>(initialMarket.timeframe ?? "1m");
  const [exchange, setExchange] = useState(initialMarket.exchange ?? "binanceus");
  const [exchanges, setExchanges] = useState<MarketExchange[]>([]);
  const [catalogue, setCatalogue] = useState<MarketCatalogue | null>(null);
  const [symbolFilter, setSymbolFilter] = useState("");
  const [snapshot, setSnapshot] = useState<MarketSnapshot | null>(null);
  const [historical, setHistorical] = useState<HistoryDataset | null>(null);
  const [strategies, setStrategies] = useState<StrategyDescriptor[]>([]);
  const [strategyId, setStrategyId] = useState("sma-cross");
  const [strategyConfig, setStrategyConfig] = useState<
    Record<string, number | boolean | string>
  >({});
  const [settings, setSettings] = useState(initialSettings);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [comparisonIds, setComparisonIds] = useState<string[]>([]);
  const [comparisonResults, setComparisonResults] = useState<BacktestResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [error, setError] = useState("");
  const [annotationKinds, setAnnotationKinds] = useState<string[]>([
    "swing",
    "bos",
    "choch",
    "liquidity-sweep",
    "fvg",
    "htf-bias",
    "order-block",
    "breaker",
    "value-zone",
    "volatility-squeeze",
    "volume-breakout",
    "pullback",
  ]);
  const requestId = useRef(0);
  const catalogueRequestId = useRef(0);
  const activeRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    localStorage.setItem(
      `quantcanvas.market.${user.id}`,
      JSON.stringify({ exchange, symbol, timeframe }),
    );
  }, [exchange, symbol, timeframe, user.id]);

  const loadMarket = useCallback(
    async (quiet = false, clear = false) => {
      activeRequest.current?.abort();
      const controller = new AbortController();
      activeRequest.current = controller;
      const currentRequest = ++requestId.current;
      if (clear) {
        setSnapshot(null);
        setResult(null);
        setComparisonResults([]);
        setError("");
      }
      if (!quiet) setLoading(true);
      try {
        const next = await fetchMarket(exchange, symbol, timeframe, controller.signal);
        if (controller.signal.aborted || currentRequest !== requestId.current)
          return;
        setSnapshot(next);
        setError("");
      } catch (reason) {
        if (controller.signal.aborted || currentRequest !== requestId.current)
          return;
        setError(
          reason instanceof Error ? reason.message : "真实市场数据读取失败",
        );
      } finally {
        if (
          !quiet &&
          !controller.signal.aborted &&
          currentRequest === requestId.current
        )
          setLoading(false);
      }
    },
    [exchange, symbol, timeframe],
  );

  useEffect(() => {
    fetchMarketExchanges()
      .then(setExchanges)
      .catch((reason) => setError(reason instanceof Error ? reason.message : "交易所目录读取失败"));
  }, []);

  useEffect(() => {
    const currentRequest = ++catalogueRequestId.current;
    setCatalogue(null);
    setSymbolFilter("");
    setLoading(true);
    fetchMarketCatalogue(exchange)
      .then((next) => {
        if (currentRequest !== catalogueRequestId.current) return;
        setCatalogue(next);
        setSymbol((current) => next.symbols.includes(current) ? current : (next.symbols[0] ?? ""));
        setTimeframe((current) => next.timeframes.includes(current) ? current : (next.timeframes[0] ?? ""));
      })
      .catch((reason) => {
        if (currentRequest === catalogueRequestId.current) {
          setError(reason instanceof Error ? reason.message : "市场目录读取失败");
        }
      })
      .finally(() => {
        if (currentRequest === catalogueRequestId.current) setLoading(false);
      });
  }, [exchange]);

  useEffect(() => {
    if (!catalogue || !symbol || !timeframe) return;
    setHistorical(null);
    void loadMarket(false, true);
    return () => activeRequest.current?.abort();
  }, [exchange, symbol, timeframe, catalogue, loadMarket]);

  useEffect(() => {
    if (!autoRefresh || !catalogue || !symbol || !timeframe) return;
    const timer = window.setInterval(() => void loadMarket(true), 5_000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, catalogue, symbol, timeframe, loadMarket]);

  useEffect(() => {
    fetchStrategies()
      .then((items) => {
        setStrategies(items);
        const selected =
          items.find((item) => item.id === strategyId) ?? items[0];
        if (selected) {
          setStrategyId(selected.id);
          setStrategyConfig(
            Object.fromEntries(
              selected.parameters.map((item) => [item.name, item.default]),
            ),
          );
        }
      })
      .catch((reason) =>
        setError(reason instanceof Error ? reason.message : "策略目录读取失败"),
      );
  }, []);

  const ticker = snapshot?.ticker;
  const visibleSymbols = useMemo(() => {
    const values = catalogue?.symbols ?? [];
    const needle = symbolFilter.trim().toUpperCase();
    const matches = needle
      ? values.filter((item) => item.toUpperCase().includes(needle))
      : values;
    const limited = matches.slice(0, 200);
    return symbol && !limited.includes(symbol) ? [symbol, ...limited] : limited;
  }, [catalogue, symbol, symbolFilter]);
  const updatedAt = snapshot
    ? new Date(snapshot.fetched_at).toLocaleTimeString("zh-CN")
    : "—";
  const selectedStrategy = strategies.find((item) => item.id === strategyId);
  const activeResultStrategyId = result?.strategy_id ?? strategyId;
  const activeResultStrategy = strategies.find((item) => item.id === activeResultStrategyId);
  const activeResultConfig = activeResultStrategyId === strategyId
    ? strategyConfig
    : Object.fromEntries((activeResultStrategy?.parameters ?? []).map((item) => [item.name, item.default]));
  const researchBars = historical?.bars ?? snapshot?.bars ?? [];
  const configValid = researchBars.length >= 3 && Boolean(selectedStrategy);
  const baseAsset = symbol.split("/")[0];
  const visibleAnnotations = useMemo(
    () =>
      (result?.annotations ?? []).filter((item) =>
        annotationKinds.includes(item.kind),
      ),
    [result, annotationKinds],
  );

  async function handleBacktest() {
    if (!configValid) return;
    setRunning(true);
    setError("");
    try {
      const requested = [strategyId, ...comparisonIds.filter((id) => id !== strategyId)];
      const completed = await Promise.all(
        requested.map((id) => {
          const descriptor = strategies.find((item) => item.id === id);
          const config = id === strategyId
            ? strategyConfig
            : Object.fromEntries((descriptor?.parameters ?? []).map((item) => [item.name, item.default]));
          return runBacktest(id, researchBars, config, settings);
        }),
      );
      setComparisonResults(completed);
      setResult(completed[0] ?? null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "回测执行失败");
    } finally {
      setRunning(false);
    }
  }

  function updateSetting(key: keyof BacktestSettings, value: string) {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) {
      setSettings((current) => ({ ...current, [key]: parsed }));
      setResult(null);
      setComparisonResults([]);
    }
  }

  function chooseStrategy(nextId: string) {
    const next = strategies.find((item) => item.id === nextId);
    if (!next) return;
    setStrategyId(nextId);
    setStrategyConfig(
      Object.fromEntries(
        next.parameters.map((item) => [item.name, item.default]),
      ),
    );
    setResult(null);
    setComparisonResults([]);
  }

  return (
    <main>
      <PageHeader
        active="market"
        user={user}
        onNavigate={onNavigate}
        onLogout={onLogout}
        status={<div className={`connection ${error ? "offline" : ""}`}><i />{error ? "数据异常" : snapshot ? "真实公共行情" : "正在连接行情"}</div>}
      />

      <section className="toolbar">
        <input
          className="symbol-search"
          value={symbolFilter}
          onChange={(event) => setSymbolFilter(event.target.value)}
          placeholder="搜索交易对"
          aria-label="搜索交易对"
        />
        <select
          value={exchange}
          onChange={(event) => setExchange(event.target.value)}
          aria-label="交易所"
        >
          {(exchanges.length ? exchanges : [{ id: "binanceus", name: "Binance US" }]).map((item) => (
            <option value={item.id} key={item.id}>{item.name} · {item.id}</option>
          ))}
        </select>
        <select
          value={symbol}
          onChange={(event) => setSymbol(event.target.value as SymbolName)}
          aria-label="交易对"
        >
          {(visibleSymbols.length ? visibleSymbols : [symbol]).map((item) => (
            <option value={item} key={item}>
              {item}
            </option>
          ))}
        </select>
        <div className="quote">
          <strong>{ticker ? number.format(ticker.last) : "—"}</strong>
          <span className={(ticker?.change_pct_24h ?? 0) >= 0 ? "up" : "down"}>
            {ticker ? `${ticker.change_pct_24h.toFixed(2)}%` : "—"}
          </span>
        </div>
        <div className="source">
          <b>{snapshot?.source ?? "连接中"}</b>
          <small>更新 {updatedAt}</small>
        </div>
        <div className="spacer" />
        {(catalogue?.timeframes ?? [timeframe]).map((item) => (
          <button
            type="button"
            key={item}
            className={`timeframe ${timeframe === item ? "active" : ""}`}
            aria-pressed={timeframe === item}
            onClick={() => setTimeframe(item)}
          >
            {item}
          </button>
        ))}
        <label className="refresh">
          <input
            type="checkbox"
            checked={autoRefresh}
            onChange={(event) => setAutoRefresh(event.target.checked)}
          />
          5 秒刷新
        </label>
        <button
          className="ghost"
          onClick={() => void loadMarket()}
          disabled={loading}
        >
          立即刷新
        </button>
      </section>

      <HistoryDownloadPanel
        symbol={symbol}
        timeframe={timeframe}
        exchange={exchange}
        selectedJobId={historical?.job_id ?? null}
          onLoad={(dataset) => {
            setHistorical(dataset);
            setResult(null);
            setComparisonResults([]);
        }}
      />

      {historical && (
        <div className="research-source">
          <span>
            历史研究 · {historical.source} · {historical.bars.length} 根闭合 K 线 · {new Date(historical.start_at).toLocaleDateString("zh-CN")} 至 {new Date(historical.end_at).toLocaleDateString("zh-CN")}
          </span>
          <button type="button" className="ghost" onClick={() => { setHistorical(null); setResult(null); setComparisonResults([]); }}>
            返回实时行情
          </button>
        </div>
      )}

      {error && (
        <div className="error-banner">
          <strong>数据未更新：</strong>
          {error}
          <button className="danger" type="button" onClick={() => void loadMarket()}>重试</button>
        </div>
      )}

      <section className="workspace">
        <aside className="strategy-panel">
          <h3>策略研究</h3>
          <StrategyConfigFields
            strategies={strategies}
            strategyId={strategyId}
            config={strategyConfig}
            onSelect={chooseStrategy}
            onChange={(next) => {
              setStrategyConfig(next);
              setResult(null);
              setComparisonResults([]);
            }}
          />
          <div className="strategy-compare-picker">
            <strong>同基线对比</strong>
            <small>主策略使用上方配置；对比策略使用 catalogue 默认参数。</small>
            {strategies.filter((item) => item.id !== strategyId).map((item) => (
              <label key={item.id}>
                <input
                  type="checkbox"
                  checked={comparisonIds.includes(item.id)}
                  onChange={(event) => {
                    setComparisonIds((current) => event.target.checked
                      ? [...current, item.id]
                      : current.filter((id) => id !== item.id));
                    setResult(null);
                    setComparisonResults([]);
                  }}
                />
                {item.name}
              </label>
            ))}
          </div>
          <label>
            初始资金 (USDT)
            <input
              type="number"
              min="1"
              step="1000"
              value={settings.initial_cash}
              onChange={(event) =>
                updateSetting("initial_cash", event.target.value)
              }
            />
          </label>
          <label>
            手续费率
            <input
              type="number"
              min="0"
              max="0.1"
              step="0.0001"
              value={settings.fee_rate}
              onChange={(event) =>
                updateSetting("fee_rate", event.target.value)
              }
            />
          </label>
          <label>
            滑点率
            <input
              type="number"
              min="0"
              max="0.1"
              step="0.0001"
              value={settings.slippage_rate}
              onChange={(event) =>
                updateSetting("slippage_rate", event.target.value)
              }
            />
          </label>
          <label>
            单笔风险比例
            <input
              type="number"
              min="0.001"
              max="1"
              step="0.001"
              value={settings.risk_fraction}
              onChange={(event) =>
                updateSetting("risk_fraction", event.target.value)
              }
            />
          </label>
          <label>
            最大仓位 / 权益
            <input
              type="number"
              min="0.01"
              max="10"
              step="0.1"
              value={settings.max_position_fraction}
              onChange={(event) =>
                updateSetting("max_position_fraction", event.target.value)
              }
            />
          </label>
          {!configValid && (
            <p className="validation">至少需要 3 根闭合 K 线和一个可用策略。</p>
          )}
          <button
            className="primary run"
            disabled={!configValid || running}
            onClick={handleBacktest}
          >
            {running ? "正在回测…" : comparisonIds.length ? `对比 ${comparisonIds.length + 1} 个策略` : "运行回测"}
          </button>
          <button
            type="button"
            className="ghost promote-paper"
            disabled={!result || running}
            onClick={() =>
              onOpenPaper({
                name: `${exchange} · ${symbol} · ${activeResultStrategy?.name ?? activeResultStrategyId}`,
                market_exchange: exchange,
                symbol,
                timeframe,
                strategy_id: activeResultStrategyId,
                strategy_config: activeResultConfig,
                ...settings,
                from_backtest: true,
                research_source: historical ? `${historical.source} 历史任务` : "实时公共快照",
                research_bars_count: researchBars.length,
              })
            }
          >
            用此回测配置创建 Paper Bot
          </button>
          <small className="model">
            {selectedStrategy?.source ?? ""}
            <br />
            回测数据：{historical ? `${historical.source} 历史任务（${researchBars.length} 根）` : `实时公共快照（${researchBars.length} 根）`}
            <br />
            当前仅研究/回测模式，不会提交实盘订单。风险定仓仅在策略输出保护止损时生效。
          </small>
        </aside>

        <div className="main-panel">
          <section className="chart-panel">
            {loading && !snapshot && !historical && (
              <div className="loading">正在连接公开市场数据…</div>
            )}
            <KlineChart
              bars={researchBars}
              drawingKey={`${user.id}:${symbol}:${timeframe}`}
              dataKey={historical ? `history:${historical.job_id}` : `live:${symbol}:${timeframe}`}
              annotations={visibleAnnotations}
            />
            <div className="market-stats">
              {historical ? (
                <>
                  <span>数据源 <b>{historical.source}</b></span>
                  <span>区间起点 <b>{new Date(historical.bars[0].timestamp).toLocaleString("zh-CN")}</b></span>
                  <span>区间终点 <b>{new Date(historical.bars.at(-1)!.timestamp).toLocaleString("zh-CN")}</b></span>
                </>
              ) : (
                <>
                  <span>24h 高 <b>{ticker ? number.format(ticker.high_24h) : "—"}</b></span>
                  <span>24h 低 <b>{ticker ? number.format(ticker.low_24h) : "—"}</b></span>
                  <span>24h 量 <b>{ticker ? number.format(ticker.volume_24h) : "—"} {baseAsset}</b></span>
                </>
              )}
              <span>
                K 线 <b>{researchBars.length}</b>
              </span>
            </div>
          </section>

          <section className="report">
            <div className="report-title">
              <h3>{comparisonResults.length > 1 ? "策略对比" : "回测结果"}</h3>
              <small>{result?.execution_model ?? "配置参数后运行回测"}</small>
            </div>
            {result ? (
              <>
                {comparisonResults.length > 1 && (
                  <div className="strategy-comparison-table fills-table">
                    <table>
                      <thead><tr><th>策略</th><th>版本</th><th>收益率</th><th>最大回撤</th><th>期末权益</th><th>成交</th></tr></thead>
                      <tbody>{[...comparisonResults].sort((a, b) => b.return_pct - a.return_pct).map((item) => {
                        const descriptor = strategies.find((strategy) => strategy.id === item.strategy_id);
                        const selected = result.strategy_id === item.strategy_id;
                        return <tr
                          key={item.strategy_id}
                          className={selected ? "active" : ""}
                          tabIndex={0}
                          aria-selected={selected}
                          onClick={() => setResult(item)}
                          onKeyDown={(event) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault();
                              setResult(item);
                            }
                          }}
                        >
                          <td>{descriptor?.name ?? item.strategy_id}</td><td>{item.strategy_version}</td><td className={item.return_pct >= 0 ? "up" : "down"}>{item.return_pct.toFixed(2)}%</td><td className="down">{item.max_drawdown_pct.toFixed(2)}%</td><td>{number.format(item.final_equity)}</td><td>{item.fill_count}</td>
                        </tr>;
                      })}</tbody>
                    </table>
                    <small>点击策略行可切换 K 线标注、成交明细和 Paper Bot 配置。</small>
                  </div>
                )}
                <div className="metrics">
                  <Metric
                    label="期末权益"
                    value={`${number.format(result.final_equity)} USDT`}
                  />
                  <Metric
                    label="收益率"
                    value={`${result.return_pct.toFixed(2)}%`}
                    tone={result.return_pct >= 0 ? "up" : "down"}
                  />
                  <Metric
                    label="最大回撤"
                    value={`${result.max_drawdown_pct.toFixed(2)}%`}
                    tone="down"
                  />
                  <Metric
                    label="总手续费"
                    value={`${number.format(result.total_fees)} USDT`}
                  />
                  <Metric label="成交次数" value={String(result.fill_count)} />
                </div>
                <EquityChart series={(comparisonResults.length ? comparisonResults : [result]).map((item, index) => ({
                  id: item.strategy_id,
                  label: strategies.find((strategy) => strategy.id === item.strategy_id)?.name ?? item.strategy_id,
                  color: comparisonColors[index % comparisonColors.length],
                  points: item.equity_curve,
                }))} />
                {result.annotations.length > 0 && (
                  <div className="annotation-summary">
                    <strong>策略结构事件</strong>
                    <div className="annotation-filters">
                      {[
                        "swing",
                        "bos",
                        "choch",
                        "liquidity-sweep",
                        "fvg",
                        "htf-bias",
                        "order-block",
                        "breaker",
                        "value-zone",
                        "volatility-squeeze",
                        "volume-breakout",
                        "pullback",
                      ].map(
                        (kind) => (
                          <button
                            type="button"
                            className={annotationKinds.includes(kind) ? "active" : ""}
                            aria-pressed={annotationKinds.includes(kind)}
                            key={kind}
                            onClick={() =>
                              setAnnotationKinds((current) =>
                                current.includes(kind)
                                  ? current.filter((item) => item !== kind)
                                  : [...current, kind],
                              )
                            }
                          >
                            {kind.toUpperCase()}
                          </button>
                        ),
                      )}
                    </div>
                    <div>
                      {Object.entries(
                        result.annotations.reduce<Record<string, number>>(
                          (counts, item) => ({
                            ...counts,
                            [item.kind]: (counts[item.kind] ?? 0) + 1,
                          }),
                          {},
                        ),
                      ).map(([kind, count]) => (
                        <span key={kind}>
                          {kind.toUpperCase()} <b>{count}</b>
                        </span>
                      ))}
                    </div>
                    <small>
                      最近：
                      {result.annotations
                        .slice(-4)
                        .map(
                          (item) =>
                            `${new Date(item.timestamp).toLocaleTimeString("zh-CN")} ${item.label}`,
                        )
                        .join(" · ")}
                    </small>
                  </div>
                )}
                <div className="fills-table">
                  <table>
                    <thead>
                      <tr>
                        <th>时间</th>
                        <th>方向</th>
                        <th>数量</th>
                        <th>价格</th>
                        <th>手续费</th>
                        <th>原因</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.fills.length ? (
                        result.fills
                          .slice()
                          .reverse()
                          .map((fill, index) => (
                            <tr key={`${fill.timestamp}-${index}`}>
                              <td>
                                {new Date(fill.timestamp).toLocaleString(
                                  "zh-CN",
                                )}
                              </td>
                              <td
                                className={fill.side === "buy" ? "up" : "down"}
                              >
                                {fill.side === "buy" ? "买入" : "卖出"}
                              </td>
                              <td>{fill.quantity.toFixed(6)}</td>
                              <td>{number.format(fill.price)}</td>
                              <td>{fill.fee.toFixed(4)}</td>
                              <td>{fill.reason}</td>
                            </tr>
                          ))
                      ) : (
                        <tr>
                          <td colSpan={6}>当前区间没有产生策略成交。</td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <div className="empty-report">
                使用左侧真实可调参数运行回测，结果将在这里显示。
              </div>
            )}
          </section>
        </div>
      </section>
    </main>
  );
}

function Metric({
  label,
  value,
  tone = "",
}: {
  label: string;
  value: string;
  tone?: string;
}) {
  return (
    <div>
      <small>{label}</small>
      <strong className={tone}>{value}</strong>
    </div>
  );
}
