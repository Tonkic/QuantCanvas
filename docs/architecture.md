# 架构说明

QuantCanvas 采用六边形架构：领域内核不认识 CCXT、券商 SDK、FastAPI 或图表库，外部能力通过协议接入。

## 选择运行方式

使用 [Rust 原生工作台](native-desktop.md) 回放分区或连接公共行情。使用 [轻量管理端](deployment.md) 查看 Rust 增量账本。原有 Web 工作台和登录服务继续可用。桌面端不启动后台调度器，也不持有账户会话。

| Rust 模块 | 职责 | 依赖边界 |
| --- | --- | --- |
| `qc-market-data` | 校验市场身份、周期、OHLCV 和闭合时间，构造不可变 `History` | 不依赖存储或 UI |
| `qc-history-parquet` | 读取 v1、v2 行情，合并已闭合的近期快照到 v2 文件 | 分区加锁、去重、验证后替换，不提交订单 |
| `qc-indicators` | 增量均线和 ATR、策略滚动窗口、按需计算的 97 项图表指标 | 图表序列由桌面端按行情快照缓存，不把回绘数据传给策略 |
| `qc-execution` | 用单标的账户记录现金和持仓，按开盘、盘中和收盘阶段模拟成交 | 内部分离 `portfolio` 和 `risk`，不访问交易所或 UI |
| `qc-research` | 从 28 项策略目录创建可恢复的 `Runner`，产生策略线与确认标注 | 回测与 Paper 共用执行器；策略只产生意图 |
| `qc-feed` | Kraken、Coinbase 公共现货与 CoinMarketCap 市场情绪适配器 | 只读公开数据；不接受自定义远程地址，情绪仅供展示 |
| `qc-paper` | 现货运行、恢复、成交序号和 SQLite 事务 | 受版本约束的本地检查点，独立于旧库 |
| `quantcanvas-server` | 会话、授权、历史查询、回测和 Paper 调度 | Axum 接口与后台作业；不接触交易所密钥 |
| `qc-charts` | 视口、光标定位和价格比例尺 | 不依赖 egui 或回测策略 |
| `quantcanvas-desktop` | 组合适配器，在后台线程加载或回放，将结果交给原生窗口 | 只在此处依赖 egui |

## Web 服务

[Windows 便携版](portable.md) 使用 Rust 服务内嵌的独立管理页和本机登录，不需要下图中的 Python API。下图描述保留完整 Web 功能的兼容模式。

```mermaid
flowchart LR
  UI["apps/web\n行情 / 研究回测 / 模拟交易"] --> API["FastAPI\nREST"]
  Remote["/remote 管理页"] --> API
  Remote --> Rust["Axum /api/native"]
  Rust --> Ledger["独立增量账本"]
  Rust -.只读会话和账号状态.-> Users["quantcanvas.db"]
  API --> Users
  API --> Archive["Parquet 行情分区"]
  Rust --> Archive
  Desktop --> Archive
  Rust --> Runner["Rust Runner"]
  Desktop["原生工作台"] --> Runner
  Desktop --> Feed["公开行情"]
  Rust --> Feed
  API --> S["Strategy"]
  API --> B["Backtest"]
  B --> S
  B --> P["Portfolio"]
  S --> I["Indicator"]
  C["Connectors\nMarket / private accounts"] --> M["Market protocols"]
  C --> A["ExchangeAccountConnector\nverify / balances"]
  M --> B
  M --> S
  R["Plugin registry"] -.发现.-> S
  R -.发现.-> I
  R -.发现.-> C
  E["Core DTO\nBar / Trade Intent"] --- S
  E --- B
  E --- P
  E --- C
```

## 依赖规则

1. `quantcanvas/core` 不依赖任何业务模块。
2. 指标是纯计算；策略只产生 `TradeIntent`，不直接调用交易所。
3. 回测和实盘共享领域对象与策略接口，但各自实现时钟与成交语义。
4. `connectors` 负责把供应商数据转换为 QuantCanvas DTO，供应商特有参数不能渗入领域内核。
5. Web 通过 API 使用后端；KLineCharts 封装在单个图表组件内。

## 当前数据与回测语义

- 完整 Web 工作台通过 CCXT 读取公开行情，不会静默生成模拟数据或换用另一家交易所。页面动态列出具备 OHLCV 的交易所，再加载所选交易所的活跃现货交易对和支持周期。
- 完整 Web 主图按所选周期的 UTC 收盘边界刷新，隐藏时暂停展示轮询。原生行情适配器用 REST 读取闭合 K 线，用 WebSocket 订阅最新报价。
- 桌面端保留完整时间线，服务端以 4,096 行为一批读取同一分区。两端共用 `BarSequence` 校验时间、价格与闭合状态。参阅 [存储分层和恢复流程](storage.md)。
- SMA 策略在一根 K 线收盘后计算信号，模拟成交发生在下一根同标的 K 线开盘价，再叠加配置的滑点与手续费。
- 两端回测均使用单标的 OHLCV，支持现货和永续。永续使用简化的保证金、强平和资金费模型，不模拟订单簿深度或部分成交。便携版支持双均线和两类突破；`legacy-python` 仅供兼容性对照，默认不编入程序。参阅 [原生回测规则](native-desktop.md)。

> [!IMPORTANT]
> 普通回测使用 `backtest-engine-v3`。开盘跳空先于待成交指令，盘中高低价不再影响原定的开盘退出。永续买入调仓不套用现货现金上限。旧缓存不会被新请求命中，已保存结果仍可按 ID 查看。
>
> 旧版 Python Paper 的所有运行沿用旧现货成交顺序，以免重放改变稳定成交 ID 对应的内容。新建 Rust Paper 使用独立版本、独立 ID 和独立数据库，两套运行不互相导入或自动接管。

## 账号与交易所凭据

- SQLite 保存用户、服务端会话和加密后的交易所凭据；密码使用 Argon2id，不可逆存储。
- 登录状态使用随机不透明令牌，数据库只保存令牌摘要；浏览器 Cookie 为 HttpOnly、SameSite=Lax。所有状态修改接口还要求与会话绑定的 CSRF 令牌。
- 角色为 `admin` 与 `user`。管理员可创建、启停用户与调整角色，但无权读取任何用户的 API Key/Secret 明文。
- API Key 与 Secret 使用独立 Fernet 主密钥加密。API 只返回 Key 掩码、环境、验证状态和时间。
- 私有账户 Module 暴露统一的 `ExchangeAccountConnector` Interface，提供 `verify()` 和 `balances()`；CCXT Adapter 从当前 CCXT 安装动态发现全部交易所、所需凭据和环境，隐藏签名、基础限频、环境切换和供应商响应，余额统一为 `asset/free/locked/total`。这个深 Module 使供应商知识保持 Locality，Passphrase、UID、Private Key、地域域名和模拟盘标头不会渗入领域内核。
- Binance、Gate.io 与 OKX 的私有请求由 CCXT 维护，QuantCanvas 通过 `fetch_balance()` 使用对应的签名只读端点，并把 CCXT 异常映射为不泄露请求内容的用户消息。启用 `enableRateLimit` 与 `adjustForTimeDifference`。
- Binance.US 使用独立的 `binanceus` Adapter；Binance Spot Testnet 和 OKX Demo 使用 CCXT sandbox。OKX Global、US/AU、EEA 分别配置 `www.okx.com`、`us.okx.com`、`eea.okx.com` hostname。Gate.io 没有现货 sandbox，其 Testnet 配置明确使用期货环境。
- 启动时会自动把旧 Binance/Gate 凭据表迁移为包含 OKX Passphrase 字段的新结构，并保留已有密文。
- 凭据以一个通用加密 JSON 存储，不把 CCXT 的认证字段固化为数据库列；旧版 Binance/Gate/OKX 的独立密文字段会在启动时无损迁移。
- 单机部署适用 SQLite。多实例部署应迁移 PostgreSQL、集中式会话/密钥管理和审计日志。

## 当前功能边界与精简原则

- 行情页 `App.tsx` 只负责市场数据、历史浏览、指标/绘图和已保存策略叠加；研究与回测统一由 `BacktestPage.tsx` 承担，不保留第二套研究入口和跨页选择状态。
- 回测比较、详情和推广 Paper 以持久结果的配置快照为准；编辑器只影响下一次运行。`PaperDraft` 仅包含 Paper 实际支持的创建字段及来源说明，永续结果仍禁止推广。
- 批量历史回测使用 `?view=comparison`。服务先保存完整结果，再返回原始指标和按 760 个横轴像素分桶的曲线，保留首尾、极值和原序号。未取得保存 ID 时仍返回完整结果。此参数不参与缓存键，也不等同于 `include_detail=false`。Web 按结果 ID 读取当前详情；翻页只读取 K 线。旧的摘要或局部记录仍按保存参数补全。
- 历史任务接口回放整个任务区间，日期自动复用要求市场和 UTC 起止时间完全匹配。更大的覆盖任务不等于用户选择的回测区间。
- 移除未被生产调用的同步 EventBus，保留直接调用的共享回测引擎、Strategy Registry、Completed Bar History 和 Paper Ledger。删除 Module 应消除复杂度，而非把其安全约束转移给多个调用方。
- Paper 调度、历史下载和 Sandbox 状态机已经实现；实盘下单仍关闭。身份隔离、CSRF、加密、防前视和订单幂等不属于可删冗余。
- Hummingbot/vn.py 继续隔离托管。启动可用性取决于显式命令或可执行文件，不再做没有启动入口意义的 Python 模块安装探测。

## 运行平台

开发启动器的核心实现位于 `quantcanvas/cli.py`，使用 Python 标准库管理子进程：

- Windows 兼容模式：`start-legacy.cmd`；默认 `start.cmd` 直接运行原生桌面程序。
- Ubuntu/Linux/macOS：`start.sh`
- 任意已安装 uv 的平台：`uv run quantcanvas-dev`

兼容启动器在 POSIX 平台为子进程创建独立进程组，在 Windows 上共享控制台中断事件。只有兼容版开发服务器支持 `--host 0.0.0.0 --no-browser`。独立管理端仅监听本机。
