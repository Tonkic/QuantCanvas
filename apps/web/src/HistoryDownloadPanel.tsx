import { useEffect, useMemo, useState } from "react";
import { historyApi } from "./api";
import type { HistoryDataset, HistoryDownloadJob } from "./types";

const statusLabel: Record<HistoryDownloadJob["status"], string> = {
  queued: "等待中",
  running: "下载中",
  cancelling: "正在取消",
  cancelled: "已取消",
  completed: "已完成",
  failed: "失败",
};

function localInput(date: Date): string {
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return shifted.toISOString().slice(0, 16);
}

export default function HistoryDownloadPanel({
  symbol,
  timeframe,
  exchange,
  selectedJobId,
  onLoad,
}: {
  symbol: string;
  timeframe: string;
  exchange: string;
  selectedJobId: string | null;
  onLoad: (dataset: HistoryDataset) => void;
}) {
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState(() => localInput(new Date(Date.now() - 30 * 86_400_000)));
  const [end, setEnd] = useState(() => localInput(new Date()));
  const [jobs, setJobs] = useState<HistoryDownloadJob[]>([]);
  const [busy, setBusy] = useState(false);
  const [loadingJob, setLoadingJob] = useState<string | null>(null);
  const [deletingJob, setDeletingJob] = useState<string | null>(null);
  const [error, setError] = useState("");

  async function reload(quiet = false) {
    try {
      const next = await historyApi.jobs();
      setJobs(next);
      if (!quiet) setError("");
    } catch (reason) {
      if (!quiet) setError(reason instanceof Error ? reason.message : "下载任务读取失败");
    }
  }

  useEffect(() => {
    if (!open) return;
    void Promise.all([
      reload(),
    ]).catch((reason) => setError(reason instanceof Error ? reason.message : "下载面板初始化失败"));
  }, [open]);

  const active = useMemo(
    () => jobs.some((job) => ["queued", "running", "cancelling"].includes(job.status)),
    [jobs],
  );

  useEffect(() => {
    if (!open || !active) return;
    const timer = window.setInterval(() => void reload(true), 2_000);
    return () => window.clearInterval(timer);
  }, [open, active]);

  async function create() {
    setBusy(true);
    setError("");
    try {
      await historyApi.create({
        exchange,
        symbol,
        timeframe,
        start: new Date(start).toISOString(),
        end: new Date(end).toISOString(),
        page_size: 500,
      });
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "任务创建失败");
    } finally {
      setBusy(false);
    }
  }

  async function cancel(jobId: string) {
    setError("");
    try {
      await historyApi.cancel(jobId);
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "任务取消失败");
    }
  }

  async function load(jobId: string) {
    setLoadingJob(jobId);
    setError("");
    try {
      onLoad(await historyApi.bars(jobId));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "历史数据加载失败");
    } finally {
      setLoadingJob(null);
    }
  }

  async function remove(jobId: string) {
    setDeletingJob(jobId);
    setError("");
    try {
      await historyApi.remove(jobId);
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "任务删除失败");
    } finally {
      setDeletingJob(null);
    }
  }

  return (
    <section className={`history-download ${open ? "open" : ""}`}>
      <button className="history-toggle" type="button" aria-expanded={open} aria-controls="history-download-content" onClick={() => setOpen((value) => !value)}>
        <span><strong>历史数据仓库</strong><small>CCXT → Polars → Parquet / DuckDB</small></span>
        <span>{active ? "任务运行中" : open ? "收起" : "管理下载"}</span>
      </button>
      {open && (
        <div className="history-content" id="history-download-content">
          <div className="history-form">
            <label>交易所<input value={exchange} readOnly /></label>
            <label>交易对<input value={symbol} readOnly /></label>
            <label>周期<input value={timeframe} readOnly /></label>
            <label>开始<input type="datetime-local" value={start} onChange={(event) => setStart(event.target.value)} /></label>
            <label>结束<input type="datetime-local" value={end} onChange={(event) => setEnd(event.target.value)} /></label>
            <button className="primary" type="button" disabled={busy || !start || !end} onClick={() => void create()}>
              {busy ? "正在创建…" : "开始下载"}
            </button>
          </div>
          {error && <div className="history-error">{error}</div>}
          <div className="history-jobs">
            {jobs.length === 0 ? <p>还没有历史下载任务。</p> : jobs.slice(0, 8).map((job) => (
              <article key={job.id}>
                <div className="history-job-head">
                  <strong>{job.exchange} · {job.symbol} · {job.timeframe}</strong>
                  <span className={`runtime-status ${job.status}`}>{statusLabel[job.status]}</span>
                </div>
                <small>{new Date(job.start_at).toLocaleString("zh-CN")} → {new Date(job.end_at).toLocaleString("zh-CN")}</small>
                <div className="history-progress">
                  <span>{job.rows_downloaded.toLocaleString("zh-CN")} 根 K 线</span>
                  <span>{job.pages_downloaded} 页</span>
                  <span>更新 {new Date(job.updated_at).toLocaleTimeString("zh-CN")}</span>
                </div>
                {job.error_message && <em>{job.error_message}</em>}
                {["queued", "running"].includes(job.status) && (
                  <button className="ghost" type="button" onClick={() => void cancel(job.id)}>取消</button>
                )}
                {job.status === "completed" && (
                  <button
                    className={selectedJobId === job.id ? "primary" : "ghost"}
                    type="button"
                    disabled={loadingJob === job.id || job.rows_downloaded < 3}
                    onClick={() => void load(job.id)}
                  >
                    {loadingJob === job.id
                      ? "正在加载…"
                      : selectedJobId === job.id
                        ? "当前研究数据"
                        : "加载到图表与回测"}
                  </button>
                )}
                {["cancelled", "completed", "failed"].includes(job.status) && (
                  <button
                    className="danger"
                    type="button"
                    disabled={deletingJob === job.id}
                    onClick={() => void remove(job.id)}
                  >
                    {deletingJob === job.id ? "删除中…" : "删除记录"}
                  </button>
                )}
              </article>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
