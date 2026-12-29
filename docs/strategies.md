# 策略与 SMC 规则

## 查看原生策略

便携版使用 Rust 注册表。执行 `runtime\quantcanvas-desktop.exe --strategies` 或登录后请求 `GET /api/native/strategies`，查看原有 27 个 ID 及新增的 `ema-cross`。在桌面左侧搜索中文名或 ID 后选择 **重新回测**。原生策略包含结构与流动性、技术突破、趋势跟踪、时间序列动量、目标波动率、日内和短线策略。只支持永续的策略不能用于现货模拟盘。

要在其他策略上研究结构，请使用 [原生工作台的独立图层](native-desktop.md)。独立图层不提交交易意图。SMC 不能证明真实机构订单，CMC 是外部市场情绪，不是 SMC 信号。

## 旧版 Web 和 Python 注册表

QuantCanvas 通过一个 Strategy Registry 暴露策略。`GET /api/strategies` 返回稳定 ID、版本、参数 schema、来源与能力；回测和 Paper Trading 从同一个 Registry 构造同一策略，不维护两套交易逻辑。

## 当前内置策略

| ID | 方法 | 能力 |
| --- | --- | --- |
| `sma-cross` | 快慢 SMA 交叉（教学示例，不带 bracket） | long-only、趋势、example |
| `smc-structure` | sweep、BOS/CHoCH、FVG、Order Block/Breaker | 多空、风险定仓、bracket、多周期 |
| `channel-breakout` | 突破此前 N 根高低价通道 | long-only、突破 |
| `adx-rsi` | ADX 趋势过滤 + RSI 回撤/退出 | TA-Lib、long-only |
| `ichimoku-cloud` | 转换线/基准线交叉 + 已形成位移云层 | 多空、ATR bracket、无未来函数 |
| `bb-keltner-squeeze` | 布林带收进 Keltner 后等待波动率释放 | 多空、TA-Lib、ATR bracket、无未来函数 |
| `obv-rsi-breakout` | 前序通道突破 + OBV/EMA 与 RSI 确认 | 多空、TA-Lib、ATR bracket、风险定仓、无未来函数 |

策略只在 K 线收盘后生成 Trade Intent，统一执行引擎在下一根 K 线开盘成交。Bracket 使用保守 OHLC 语义：同一根 K 线同时触及止损和目标时，固定按止损优先。回测尚不模拟保证金、资金费率、部分成交或限价排队，因此结果不能当作实盘表现。

## SMC 客观化定义

规则参考 [Tangly 的订单流与 SMC 文章](https://blog.tangly1024.com/article/order-flow-smc) 与本地 `ICT的SMC` 笔记，但实现是 QuantCanvas 自行编写的确定性规则：

- Swing：候选高/低点严格高于/低于左右各 `swing_length` 根 K 线；右侧窗口完成后才确认。
- BOS：收盘越过最新已确认 Swing，且与当前结构方向一致；影线越过不算。
- CHoCH：收盘第一次反向越过已确认 Swing。
- Sell-side sweep：最低价跌破 Swing Low、收盘重新站回该价位；Buy-side 对称。
- FVG：第三根最低价高于第一根最高价，或第三根最高价低于第一根最低价。
- 原始入场：`setup_window` 内发生 sweep，随后收盘突破对侧 Swing。止损使用 sweep 极值，目标使用 `risk_reward` 倍初始风险。
- 高周期过滤只读取由 `CompletedBarHistory` 发布的已闭合高周期 K 线。

这些规则只能描述 OHLCV 几何，不能证明真实止损分布、“聪明钱”、操纵或机构订单。真实订单流需要逐笔成交、aggressor side、L2 深度和挂撤单数据。

## Order Block、Breaker 与折溢价区

`smc-structure` 0.5 提供 `order-block-retest` 入场模式。合格 Order Block 要求先发生流动性 sweep，随后在 `setup_window` 内出现同向 FVG 与真实收盘结构突破；突破 K 线实体还必须达到 `ATR(atr_period) × displacement_atr`，再取突破前最后一根反向 K 线的完整高低区间。sweep 之前的 FVG、反向 FVG、陈旧 FVG 和弱位移都不能创建 Order Block。

- `structure-break` 保留突破确认即入场的原语义。
- `order-block-retest` 在突破时只创建区域，等待后续已闭合 K 线回测区域才生成 Trade Intent。
- 多头 OB 收盘跌破下沿、空头 OB 收盘突破上沿即失效，并标记为反向 Breaker；失效区域不会入场。
- 最近已确认 Swing High/Low 的 50% 中点定义折价/溢价区。启用 `require_value_zone` 后，多头回测必须在折价侧，空头必须在溢价侧。
- `minimum_pullbacks` 默认关闭。设为 2 后，多头必须在 OB 创建后确认两个 Swing Low、空头必须确认两个 Swing High，再由更晚的一根闭合 K 线触碰才可入场；摆点仍等待完整右侧窗口，确认摆点的同一根 K 线不会兼作回测，所以不会假定未知的 K 线内先后顺序。该规则是对本地 ICT 笔记“右侧流动性至少两次回撤”的确定性映射，不代表真实挂单或逐笔订单流。
- FVG、OB、Breaker、折价/溢价区都输出为图表 annotation。

## FMZ 参考边界

[FMZ strategies wiki](https://github.com/fmzquant/strategies/wiki#python) 聚合了大量社区策略，但不少条目实际是 Pine Script 文档。QuantCanvas 只提炼公开数学规则并独立实现，不复制脚本。当前采用了通道突破、ADX-RSI、Ichimoku Cloud、BB-Keltner Squeeze 与成交量确认突破思路。

OBV-RSI 策略只使用闭合 OHLCV：当前收盘必须突破此前 Donchian 通道，OBV 相对其 EMA 与 RSI 阈值共同确认方向，并用 ATR 生成 bracket。这里的 volume 是交易所提供的普通 K 线成交量，不是逐笔主动买卖量，也不代表 CVD 或真实订单流。

Ichimoku 的先行带虽然名称含“先行”，实现只读取 `displacement` 根之前已经计算出的云层，绝不把当前值写回过去或读取未来 K 线。明确声称重绘、依赖缺失数据或以高风险加仓作为核心的候选不会进入 catalogue。

## 暂不进入交易信号

- PO3：积累、操纵、派发的阶段边界仍较主观，先作为研究概念。
- Killzone：需要交易所时间、时区与夏令时策略，没有可靠会话规则时不按名称硬实现。
- CVD divergence：需要 taker buy/sell 或逐笔方向数据，不能用普通成交量冒充。
- RSI-VWAP 候选：参考文档明确涉及重绘，不进入无未来函数的策略 Registry。
