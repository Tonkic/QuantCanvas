# 持久化模拟交易

QuantCanvas 的 Paper Trading 使用与回测相同的 Strategy、Trade Intent、风险定仓、
next-open、滑点/手续费和 bracket/OCO 成交语义，但具有独立的运行生命周期和持久账本。

## 使用方式

1. 登录后进入“模拟交易”；
2. 创建绑定交易对、周期、策略完整配置和账户风险配置的 Paper Bot；
3. 点击“启动”；
4. 点击“同步公开行情”，写入 Market Data Adapter 返回的已闭合 K 线；
5. 查看现金、权益、Position、Orders 和 Fills；
6. 点击“停止”后，实例拒绝新的行情推进。

首次同步的历史 K 线只用于预热 Strategy 状态。激活点是该批最新一根已闭合 K 线，
更早的历史信号不会被当成模拟订单。激活点产生的 Trade Intent 仍只会在下一根新 K 线
开盘成交。

## 一致性与恢复

- 相同 `run + timestamp + OHLCV` 重复写入是幂等的；
- 相同 timestamp 的不同 OHLCV 会被拒绝；
- 激活后未见过的迟到旧 K 线会被拒绝，不能事后改写交易历史；
- 推进使用 SQLite 串行事务，Bars 与派生投影原子更新；
- Strategy 版本和完整归一化配置固定在 Run 中；版本发生变化时旧 Run 停止推进；
- 重启后从持久 Bars 确定性重放，恢复 pending intent、Position、Orders、Fills 和账户；
- 当前实现优先正确性，每次有新 Bar 时重放整个 Run。后续可在不改变 Ledger Interface 的情况下加入 checkpoint。

Paper Trading 不读取私人交易所密钥，也不会调用 CCXT 下单接口。实盘执行仍保持关闭。
