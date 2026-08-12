# 聚合组件

QuantCanvas 使用“核心库直接嵌入、完整交易引擎隔离运行”的方式聚合成熟项目。这样仍然只有一个仓库、一个 Web 工作台和一个启动器，同时避免多个事件循环、依赖环境和配置目录互相破坏。

| 组件 | 聚合方式 | 当前用途 |
| --- | --- | --- |
| CCXT | 核心依赖 | 动态支持安装版本中具备 OHLCV 的交易所，统一市场目录、公开行情、凭据、环境和余额接口 |
| TA-Lib | 核心依赖 | 指标目录和指标计算 API；首版通用接口处理单输入、单输出函数 |
| Polars | 核心依赖 | K 线排序、去重和列式变换 |
| PyArrow + Parquet | 核心依赖 | 规范化历史 K 线 schema、Zstd 压缩和持久存储 |
| DuckDB | 核心依赖 | 直接查询 Parquet 历史仓库 |
| Alembic + SQLAlchemy | 核心依赖 | SQLite schema 版本管理及旧密钥表无损迁移 |
| Hummingbot | 受管子进程 | 长期 Bot、连接器和订单生命周期；不重复 CCXT 的普通账户读取 |
| vn.py | 可选依赖 + 受管子进程 | 股票、期货 Gateway 与 Event Engine |

这里的“聚合”不是把所有项目源码复制进同一个 Python 进程。CCXT、TA-Lib 与数据栈由 QuantCanvas 直接调用；Hummingbot 和 vn.py 则由统一管理员界面托管其独立进程、日志与健康探针。当前两类运行时还不共享 QuantCanvas 的 Strategy Registry、Paper Ledger 或用户交易所密钥，也不会绕过 sandbox-only 订单边界。后续接入它们的 API/RPC 时，应通过显式 Adapter 转换 Trade Intent、订单状态和持仓，而不是让两个事件引擎直接操作同一份内部状态。

## 历史数据

公开行情接口每次成功取回快照后会自动归档；市场页也可创建受认证保护的 CCXT
后台下载任务。浏览器不能向仓库任意写入 K 线。目录默认为 `data/history`，可通过
`QUANTCANVAS_HISTORY_DIR` 修改。布局为：

```text
data/history/source=binance/symbol=BTC-USDT/timeframe=1m/bars.parquet
```

同一 `source + symbol + timeframe + timestamp` 自动去重，不同交易所的 K 线不会互相覆盖。
写入使用同目录临时文件和原子替换；单个进程内对分区加锁。多实例服务器部署时，应把写入
任务收敛到一个进程或使用外部任务队列。

## 数据库迁移

`AuthService` 初始化时执行 `alembic upgrade head`。已有但没有 `alembic_version` 的数据库会自动建立版本记录；旧版 Binance/Gate/OKX 独立密文字段会被解密后立即重新加密为通用 CCXT JSON 密文，不会写入明文。手动迁移可执行：

```bash
uv run alembic upgrade head
```

## vn.py

默认环境不安装 Qt 和 vn.py，研究股票/期货时安装可选 extra：

```bash
uv sync --extra vnpy
```

具体券商/期货 Gateway 仍需按 vn.py 对应项目安装。QuantCanvas 不猜测应该启动哪个 GUI 或策略入口，需配置一个经过验证的非交互启动命令：

```bash
export QUANTCANVAS_VNPY_COMMAND='python /opt/quantcanvas-runtimes/start_vnpy.py'
```

Windows PowerShell：

```powershell
$env:QUANTCANVAS_VNPY_COMMAND = 'python D:\runtimes\start_vnpy.py'
```

## Hummingbot

Hummingbot 包含 Cython 扩展、自己的配置和事件循环，且没有可靠的 Windows 普通 wheel，因此不放入 QuantCanvas 的核心 `uv` 环境。推荐在 Ubuntu、WSL、Docker 或其官方源码环境安装，再向 QuantCanvas 提供启动命令：

```bash
export QUANTCANVAS_HUMMINGBOT_COMMAND='/opt/hummingbot/bin/hummingbot_quickstart.py'
```

若实际入口需要 Python 或参数，应把完整命令写入变量。命令只从服务器环境读取，不由浏览器提交。登录后的“系统组件”页可查看真实可用性、启动/停止（仅管理员）和最近 500 行日志。FastAPI 正常退出时会停止由它启动的所有运行时。

不配置命令时，页面明确显示 `unavailable`；QuantCanvas 不会用模拟进程冒充 Hummingbot 或 vn.py。生产部署仍建议使用 systemd/Docker 管理长期进程，并让 QuantCanvas 的受管模式只用于本地或单机环境。

## 运行时健康探针

进程存活不等于 Bot/Gateway 可用。可以为两个隔离运行时配置短时、非交互健康检查：

```bash
export QUANTCANVAS_HUMMINGBOT_HEALTHCHECK_COMMAND='/opt/checks/hummingbot-health'
export QUANTCANVAS_VNPY_HEALTHCHECK_COMMAND='/opt/checks/vnpy-rpc-heartbeat'
```

探针不经过 shell，默认 5 秒超时。退出码 0 表示 `healthy`，其他退出码、超时或无法启动表示 `unhealthy`；未配置时为 `unknown`。全部 stdout/stderr 会被丢弃，只缓存状态与检查时间。vn.py 探针可检查 RPC heartbeat，Hummingbot 探针应检查实际部署的 API 或守护进程。
