# 使用 Rust 服务接口

服务默认监听 `127.0.0.1:8010`。行情、回测和模拟盘接口相对于 `/api/native`。请勿把会话或 CSRF 令牌写入 URL。

## 选择认证模式

**独立模式**：`start-remote.cmd` 启动 `runtime/quantcanvas-server.exe --standalone --open`。访问控制台显示的本机地址 `/remote`。Rust 在没有用户库且没有存量运行时初始化账号表；已有用户用原 Argon2 密码登录。`/api/auth/status`、`bootstrap`、`login`、`me` 和 `logout` 均由 Rust 处理。只接受监听地址对应的 Host，非只读请求必须附带匹配的 Origin。会话有效期为 7 天。此模式用于本机，不要反向代理到公网。

**兼容模式**：不带参数启动 Rust 服务时不提供登录页面和认证写接口，只读校验 Python 登录服务签发的 `qc_session`。用户库由 Python 迁移。

两种模式的 `/api/native` 除健康检查外均要求有效会话。POST 请求另需 `X-CSRF-Token`。缺失或失效会话返回 401，CSRF 不匹配返回 403，其他用户的运行返回 404。不存在默认账号。

## 查询行情和运行回测

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 进程状态，不验证行情连接 |
| GET | `/strategies` | 28 个原生策略的 ID、版本、参数和永续限制 |
| GET | `/history` | 必填 `source`、`symbol`、`timeframe`；`before` 为不含端点的 UTC 毫秒，`limit` 为 1 至 2,000，默认 500 |
| POST | `/backtest` | 对本地 v2 Parquet 原生周期执行回测。可用 `start_ms` 和 `end_ms` 指定左闭右开的开盘时间范围。至少 3 根；返回摘要、最近 100 笔成交和最多 500 条 `recent_annotations`，不写旧版回测缓存 |
| GET | `/snapshot` | 上述三个市场参数。返回交易所最近的已闭合 K 线，不写本地仓库 |
| WebSocket | `/quotes` | 同样的市场参数。连接后 5 秒内将原始 CSRF 令牌作为第一条文本消息发送。收到 `market` 和 `quote`，包含 `bid`、`ask`、`last` 和 `received_ms`。每 30 秒重新验证会话 |

`/snapshot`、`/quotes` 和自动模拟盘支持 `kraken`、`coinbase`，`BTC/USD`、`ETH/USD`、`SOL/USD`，以及 `1m`、`5m`、`15m`、`1h`、`1d`。URL 中的斜杠编码为 `%2F`。本地 `/history` 不依赖此白名单，按分区内真实身份校验，不自动从 15m 合成 1h 或 4h。

`/history` 按时间升序返回已闭合的 K 线。若 `has_more` 为 `true`，下一页把当前页第一根的 `open_ms` 作为 `before`。游标之前没有记录时返回空数组和 `has_more: false`。`/history` 和 `/backtest` 都会校验整个分区；请求范围以外的重复时间戳、空值、非 UTC 时间或混合市场也会导致 422，不返回部分结果。文件内市场一致但与请求不符时返回 409。参阅 [存储说明](storage.md)。

下例是 `/backtest` 请求体。`fees`、`funding` 和 `equity` 以计价货币表示，`max_drawdown` 是比例。价格和数量是研究用浮点数，不是结算凭证。

```json
{
  "market": {"source":"kraken","symbol":"BTC/USD","timeframe":"1h"},
  "spec": {
    "id":"sma-cross",
    "settings":{"fast":10,"slow":30,"quantity":0.1,"cash":100000,"fee":0.0005,"slippage":0.0005},
    "model":{"product":"Spot","sizing":"Fixed"}
  }
}
```

- `sma-cross` 和 `ema-cross` 按 ID 选择均线。定仓支持 `"Fixed"`、`{"Exposure":0.5}`、`{"AtrRisk":0.01}`。
- `channel-breakout` 使用 `spec.breakout.lookback`、`buffer` 和 `spec.settings.quantity`。`paper-trading-range-breakout` 使用 `spec.breakout` 的 `lookback`、`exit_days`、`buffer`、`exposure`。后者窗口单位为天。不要对突破策略指定其他定仓方式。
- 仅在回测时可改用 `"product":{"Perpetual":{"leverage":10,"margin":0.1,"maintenance":0.005,"funding_8h":0}}`。

- `smc-structure` 在 `spec.smc` 下配置，例如 `{"id":"smc-structure","smc":{"entry_mode":"order-block-retest","higher_timeframe":"4h"}}`。高周期须大于当前周期并为其整数倍。标注的 `index` 是确认位置，`origin` 是来源位置，均按本次回测区间从 0 计数。
- 其余新增策略在 `spec.inputs` 下按目录中的参数名传入数值或布尔值，固定下单量使用 `spec.settings.quantity`。省略参数使用默认值。图表指标和 CMC 均不改变回测输入。

## 管理模拟盘

| 方法 | 路径 | 请求与结果 |
| --- | --- | --- |
| POST | `/paper` | 传 `market`、`spec` 和 `auto`。默认手动、已停止。返回 `id`。不要自动重试创建请求 |
| GET | `/paper` | 当前用户的运行及摘要，不加载完整成交 |
| POST | `/paper/{id}/status` | `{"running":true}` 启动；`false` 停止 |
| POST | `/paper/{id}/advance` | 手动运行专用。传 `market` 和有序 `bars` 数组，每根包含 `open_ms,open,high,low,close,volume`。每批 1 至 10,000 根，正文上限 2,000,000 字节。返回新增根数 `accepted` |
| GET | `/paper/{id}/fills` | 成交序号降序，每页最多 100 项。下一页用 `before` 传上一页最小 `seq` |

首次提交的最后一根为激活点。自动运行只接受后台公共行情，手动运行不会写共享行情仓库。手动重复提交同值不增加成交；冲突、缺口、停止或版本不一致返回 409，不提交该批次。输入校验错误返回 422，资源繁忙返回 429，上游不可用返回 502，存储异常返回 503。

每轮自动调度开始时重新读取账号状态，同一用户只查一次。已停用或不存在的用户不参与该轮；用户库不可读时整轮不推进。停用账号不会把运行标记改成已停止。要持续暂停某个运行，请通过 `status` 显式停止。

## 验证服务

在 Windows 上使用 [云端构建](portable.md)。在源码目录中可用临时数据库测试已下载的程序，不需要安装 Python 或编译器：

```powershell
.\tools\smoke-native.ps1 -Server .\runtime\quantcanvas-server.exe
```

## 核对订单与成交

`GET /api/native/paper/{id}/orders` 按订单序号倒序返回最多 100 项；用 `before` 指定上一页的最小 `seq`。`signal_ms` 是信号 K 线的开盘时间，`intent` 是该根收盘后产生的指令。`pending` 等待下一根开盘，`filled` 通过 `fill_seq` 关联成交，`cancelled` 表示没有发生策略成交。止损和止盈等保护性成交独立记账，不冒充策略指令的成交。

## 重建损坏的检查点

停止对应的 Rust 模拟盘并备份数据库。在管理端选择 **核对账本并重建检查点**，或发送 `POST /api/native/paper/{id}/rebuild`。该操作需要会话和 CSRF，会占用 SQLite 写锁。它使用当前引擎和已固定版本的策略重新计算已入账事件，核对每根快照、订单和成交。仅全部一致时更新检查点，返回 `verified_bars`。运行未停止或记录不一致返回 409。重建不会补齐上游行情缺口、修复错误的输入或重写成交。
