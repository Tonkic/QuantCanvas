import { useEffect, useMemo, useState } from "react";
import { apiRequest } from "./api";
import PageHeader, { type Page } from "./PageHeader";
import type { RuntimeInfo, StackHealth, User } from "./types";

export default function SystemPage({
  user,
  onNavigate,
  onLogout,
}: {
  user: User;
  onNavigate: (page: Page) => void;
  onLogout: () => void;
}) {
  const [health, setHealth] = useState<StackHealth | null>(null);
  const [runtimes, setRuntimes] = useState<RuntimeInfo[]>([]);
  const [indicators, setIndicators] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [logs, setLogs] = useState<Record<string, string[]>>({});
  const [message, setMessage] = useState("");
  const load = async () => {
    try {
      const [nextHealth, nextRuntimes, catalogue] = await Promise.all([
        apiRequest<StackHealth>("/api/health"),
        apiRequest<RuntimeInfo[]>("/api/runtimes"),
        apiRequest<{ functions: string[] }>("/api/indicators"),
      ]);
      setHealth(nextHealth);
      setRuntimes(nextRuntimes);
      setIndicators(catalogue.functions);
      setMessage("");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "组件状态读取失败");
    }
  };
  useEffect(() => {
    void load();
  }, []);
  const visibleIndicators = useMemo(
    () =>
      indicators.filter((name) =>
        name.toLowerCase().includes(search.toLowerCase()),
      ),
    [indicators, search],
  );
  async function control(runtime: RuntimeInfo, action: "start" | "stop" | "probe") {
    setMessage(
      `${action === "start" ? "正在启动" : action === "stop" ? "正在停止" : "正在检查"} ${runtime.name}…`,
    );
    try {
      await apiRequest(`/api/runtimes/${runtime.id}/${action}`, {
        method: "POST",
      });
      await load();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "运行时操作失败");
    }
  }
  async function readLogs(runtime: RuntimeInfo) {
    try {
      const result = await apiRequest<{ lines: string[] }>(
        `/api/runtimes/${runtime.id}/logs`,
      );
      setLogs((current) => ({ ...current, [runtime.id]: result.lines }));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "日志读取失败");
    }
  }
  return (
    <main>
      <PageHeader active="system" user={user} onNavigate={onNavigate} onLogout={onLogout} />
      <section className="settings-page system-page">
        <div className="page-title">
          <h1>聚合组件与运行时</h1>
          <p>
            核心数据组件直接运行在 QuantCanvas 中；Hummingbot 与 vn.py
            作为隔离子进程按需启停。
          </p>
        </div>
        {message && <div className="notice">{message}</div>}
        <div className="stack-grid">
          {health &&
            Object.entries(health.stack).map(([name, available]) => (
              <div className="stack-card" key={name}>
                <b>
                  {name === "talib"
                    ? "TA-Lib"
                    : name === "parquet"
                      ? "PyArrow / Parquet"
                      : name}
                </b>
                <span className={available ? "up" : "down"}>
                  {available ? "已加载" : "不可用"}
                </span>
              </div>
            ))}
          <div className="stack-card">
            <b>CCXT</b>
            <span className="up">统一交易所接口</span>
            <small>动态支持当前安装版本的全部交易所</small>
          </div>
        </div>
        <h2 className="section-title">受管运行时</h2>
        <div className="runtime-grid">
          {runtimes.map((runtime) => (
            <article className="runtime-card" key={runtime.id}>
              <div className="runtime-head">
                <div>
                  <h3>{runtime.name}</h3>
                  <p>{runtime.purpose}</p>
                </div>
                <span className={`runtime-status ${runtime.status}`}>
                  {runtime.status}
                </span>
              </div>
              <dl>
                <div>
                  <dt>可用</dt>
                  <dd>{runtime.available ? "是" : "否"}</dd>
                </div>
                <div>
                  <dt>配置</dt>
                  <dd>
                    {runtime.configured ? runtime.command_source : "未配置命令"}
                  </dd>
                </div>
                <div>
                  <dt>PID</dt>
                  <dd>{runtime.pid ?? "—"}</dd>
                </div>
                <div>
                  <dt>健康</dt>
                  <dd>{runtime.health}</dd>
                </div>
              </dl>
              {runtime.last_error && (
                <div className="form-error">{runtime.last_error}</div>
              )}
              <div className="card-actions">
                <button
                  className="primary"
                  disabled={
                    user.role !== "admin" ||
                    !runtime.available ||
                    runtime.status === "running"
                  }
                  onClick={() => void control(runtime, "start")}
                >
                  启动
                </button>
                <button
                  className="ghost"
                  disabled={user.role !== "admin" || runtime.status !== "running"}
                  onClick={() => void control(runtime, "stop")}
                >
                  停止
                </button>
                <button
                  className="ghost"
                  disabled={user.role !== "admin" || !runtime.healthcheck_configured}
                  onClick={() => void control(runtime, "probe")}
                >
                  健康检查
                </button>
                <button
                  className="ghost"
                  onClick={() => void readLogs(runtime)}
                >
                  日志
                </button>
              </div>
              {logs[runtime.id] && (
                <pre className="runtime-logs">
                  {logs[runtime.id].join("\n") || "暂无日志"}
                </pre>
              )}
            </article>
          ))}
        </div>
        <h2 className="section-title">
          TA-Lib 指标目录 <small>{indicators.length} 个</small>
        </h2>
        <input
          className="indicator-search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="搜索指标，例如 RSI、MACD、ATR"
        />
        <div className="indicator-list">
          {visibleIndicators.map((name) => (
            <code key={name}>{name}</code>
          ))}
        </div>
      </section>
    </main>
  );
}
