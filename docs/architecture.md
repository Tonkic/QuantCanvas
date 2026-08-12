# 架构说明

QuantCanvas 采用六边形架构：领域内核不认识 CCXT、券商 SDK、FastAPI 或图表库，外部能力通过协议接入。

```mermaid
flowchart LR
  UI["apps/web\n图表与工作区"] --> API["FastAPI\nHTTP / WebSocket"]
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
  E["Core DTO + EventBus"] --- S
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

- 行情只来自 CCXT 公开真实接口，不会静默生成模拟数据。页面从当前安装版本中动态列出具备 OHLCV 的交易所，再加载该交易所的活跃现货交易对和支持周期；交易所错误不会触发跨交易所静默降级，避免图表与回测混入不同来源。
- 页面每 5 秒重新获取所选交易所的闭合 K 线快照。当前使用 REST 轮询；WebSocket 增量行情属于下一阶段。
- SMA 策略在一根 K 线收盘后计算信号，模拟成交发生在下一根同标的 K 线开盘价，再叠加配置的滑点与手续费。
- 当前回测是单标的 OHLCV 模型，策略可做多或做空并使用 bracket；不模拟订单簿深度、部分成交或资金费率。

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

## 下一阶段

- 数据层：Parquet/Arrow 历史仓库、增量下载、数据质量检查
- 回测层：限价/止损订单、部分成交、多资产、基准与指标报告
- 执行层：异步订单状态机、重连、限频、幂等 client order id
- 任务层：持久化任务、日志、进度、取消与恢复
- Web：策略编辑器、指标配置、画线、回测报告和 Bot 管理
- 风控：预交易检查、敞口限制、熔断与审计日志

## 运行平台

开发启动器的核心实现位于 `quantcanvas/cli.py`，使用 Python 标准库管理子进程：

- Windows：`start.cmd`
- Ubuntu/Linux/macOS：`start.sh`
- 任意已安装 uv 的平台：`uv run quantcanvas-dev`

启动器在 POSIX 平台为前后端创建独立进程组，在 Windows 创建新的进程组；收到中断信号后会同时清理两个服务。远程开发监听通过 `--host 0.0.0.0 --no-browser` 显式开启，默认只允许本机访问。
