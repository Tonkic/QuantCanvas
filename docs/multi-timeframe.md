# 多周期与闭合 K 线语义

QuantCanvas 把交易所 OHLCV 时间戳解释为 K 线的开盘时刻。只有到达
`开盘时刻 + timeframe` 后，这根 K 线的 OHLCV 才对策略可见。

## 重采样规则

- 所有固定周期使用 UTC epoch 对齐，例如 4h 桶从 00:00、04:00、08:00 开始。
- 高周期必须是源周期的整数倍，且必须严格大于源周期。
- OHLCV 分别使用 first、max、min、last、sum 聚合。
- 一个源 K 线缺失、重复、错位或高周期桶仍在形成时，系统不会生成该高周期 K 线。
- 回测只接受一个 symbol 和一个源 timeframe，禁止把多个周期按时间戳直接混排。

这些规则集中在 `CompletedBarHistory` Module 中。Strategy 通过相同的 Interface
取得截至当前 replay step 已完成的源周期或重采样历史，不自行推断可见时刻。

## SMC 高周期方向

`smc-structure` 的 `higher_timeframe` 默认是 `off`，可选择 5m、15m、1h、4h
或 1d。启用后：

1. 系统只向高周期结构状态机发布已经闭合的完整桶；
2. 高周期 Swing 必须等待左右各 `swing_length` 根高周期 K 线确认；
3. 收盘价突破已确认 Swing 后，bias 才变为 bullish 或 bearish；
4. bias 为 neutral 或与低周期入场方向相反时，新的 SMC 入场被过滤；
5. 高周期 bias 变化作为 `htf-bias` annotation 返回，不属于用户手动画线。

这是一种可复现的 OHLCV 结构过滤，不证明机构意图或真实订单流。
