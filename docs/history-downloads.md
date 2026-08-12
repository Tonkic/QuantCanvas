# 历史数据下载

市场页的“历史数据仓库”面板会继承当前选择的 CCXT 交易所、交易对和周期，下载公开
OHLCV，并将闭合 K 线写入现有
Polars + Parquet 仓库；查询仍由 DuckDB 完成。任务状态存入 SQLite，并由 Alembic 管理迁移。

## 行为边界

- 交易所只能从当前 CCXT 的交易所目录中选择，不接受自定义 URL、主机或代理。
- symbol 和 timeframe 会在本地校验，并在请求前核对交易所的 markets、timeframes 和
  `fetchOHLCV` capability。
- 下载按时间游标分页，去除重叠、乱序和重复数据，只写入已经闭合的 K 线。
- 每页成功原子写入 Parquet 后才推进持久化游标。进程重启后，未完成任务会从游标恢复。
- 取消发生在网络请求期间时，该页会被丢弃；任务不会写入半取消的响应。
- 任务元数据按用户隔离。OHLCV 是公开行情，因此 Parquet 数据仓库由所有用户共享。
- 数据按 `exchange/source + symbol + timeframe` 隔离，避免不同交易所同一时间戳互相覆盖。
- 完成任务可以直接加载最近 2000 根区间 K 线到图表和统一回测入口。
- 错误记录只保存安全分类，不保存 CCXT 原始响应、URL、header、签名或凭据。

## 部署

当前下载管理器是 FastAPI 进程内的单 worker，适合本地使用和单进程 Ubuntu 部署。启动
Uvicorn 时保持一个 worker。未来需要多 Web worker 或多服务器时，应把任务执行器迁移到独立
服务/队列，并为同一 Parquet partition 增加跨进程锁；Hummingbot 与 vn.py 同样继续作为隔离
运行时，不嵌入 FastAPI event loop。
