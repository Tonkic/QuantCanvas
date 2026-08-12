# 参考项目

外部仓库以 `--depth 1 --filter=blob:none` 浅克隆到 `_references/`，该目录已加入 `.gitignore`，仅用于本地阅读，不属于 QuantCanvas 源码。

| 项目 | 本地目录 | 主要借鉴 | 许可证注意 |
| --- | --- | --- | --- |
| Freqtrade | `_references/freqtrade` | Strategy、Backtest、数据与任务边界 | GPL-3.0，仅借鉴架构思想，不复制实现 |
| KLineChart | `_references/klinecharts` | K 线、指标、Overlay 与交互 API | 当前开源仓库为 Apache-2.0；KLineChart Pro 商业授权需另行确认 |
| CCXT | `_references/ccxt` | 交易所统一 symbol/OHLCV/order API | MIT，复用时保留许可证 |
| Hummingbot | `_references/hummingbot` | Connector、运行时订单与 Bot 管理 | Apache-2.0，注意 NOTICE |
| vn.py | `_references/vnpy` | Gateway、EventEngine、传统金融 DTO | MIT，复用时保留许可证 |
| Superalgos | `_references/superalgos` | 数据—策略—组合的可视化工作流 | GPL-3.0，仅借鉴架构思想，不复制实现 |
| okxapi | `D:\okxapi`（工作区外） | OKX V5 鉴权、账户与地域环境接口 | MIT；仅作协议实现参考，不作为运行依赖 |

当前前端依赖的是 Apache-2.0 开源 `klinecharts` npm 包，不是 KLineChart Pro。趋势线与水平线使用其公开 Overlay API；矩形箱体是 QuantCanvas 自己注册的 Overlay 扩展。

CCXT 已从参考项目升级为 QuantCanvas 正式依赖。Binance、Binance.US、Gate.io 与 OKX 的私有账户签名、基础限频、环境切换和统一余额读取均通过 CCXT 完成；QuantCanvas 仅保留用户隔离、密钥加密、权限、领域 DTO 与安全错误转换。

OKX 实现同时以[官方 V5 API 文档](https://www.okx.com/docs-v5/en/)为准。本地 `okxapi` 的默认高次数重试、业务错误处理和下单重试策略没有复制进 QuantCanvas，尤其不会对下单类 POST 请求做盲目重试。私有账户读取由 `connectors/private_accounts.py` 中的统一 Interface 调用 CCXT Adapter 完成。
