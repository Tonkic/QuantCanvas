# QuantCanvas

**Windows 便携版**：在 `native/cloud` 分支运行 `update-native.cmd` 下载已通过 GitHub Actions 测试的程序。双击 `start.cmd` 或 `start-desktop.cmd` 打开 [原生研究工作台](docs/native-desktop.md)，双击 `start-remote.cmd` 打开本机模拟盘管理页。两个入口只运行 `runtime` 中的程序，不在本地编译，不需要 Python、Cargo 或 Node.js。参阅 [云端构建和更新](docs/portable.md)。

**原生研究**：在左侧搜索 28 个 Rust 策略（原有 27 个和新增 EMA 交叉）。图表支持 30 项主图和 67 项副图指标，可独立开启 **SMC 聪明钱**。选择 **加载 CMC 情绪** 才会联网读取 CoinMarketCap 的市场恐惧与贪婪指数。

**兼容版**：旧版完整 Web 工作台通过 `start-legacy.cmd` 或 `./start.sh` 显式启动，仍需要 Python 和 Node.js。旧版模拟盘、交易所账户、Sandbox 和 Python 插件不能由便携版接管。参阅 [部署和回退](docs/deployment.md) 与 [原生服务接口](docs/native-api.md)。

**数据库与历史行情**：单机使用两份 SQLite（业务库和原生模拟盘账本），历史 K 线使用 Zstd 压缩的 Parquet。Rust 直接读取分区，Python 使用内存 DuckDB 查询。参阅 [检查存储、备份和恢复](docs/storage.md)，了解 SQLite 运行库要求和移除 Python 的条件。

当前聚合栈包括 CCXT、TA-Lib、Polars、PyArrow/Parquet、DuckDB、Alembic，并把 Hummingbot 与 vn.py 作为可选受管运行时接入。安装方式、数据布局和运行时配置见 [聚合组件说明](docs/integrations.md)。

旧版 Web 工作台支持 Python entry point 与本地策略插件，可在同一批闭合 K 线上并行回测、排序并叠加权益曲线。原生工作台可固定图表快照进行对比。SMC 的可量化定义、数据限制与参考边界见 [策略与 SMC 规则](docs/strategies.md)。

QuantCanvas 是一个可组合的量化研究、回测与交易执行工作台。首版骨架把领域模型、策略、回测、组合与外部连接器分开，让同一策略以后可以在历史数据、模拟盘和实盘之间迁移。

## 当前能力

- 统一 `Bar`、`TradeIntent`、`OrderRequest`、`Fill` 等领域对象
- 行情连接器协议；策略、回测和模拟盘直接共享领域对象，不引入额外事件总线
- 指标协议与 SMA 实现
- 策略协议与 SMA 双均线示例策略
- CCXT 公共市场目录、动态现货交易对与交易所支持周期（无需 API Key）
- 交易所、交易对和周期切换；闭合 K 线按所选周期的 UTC 边界后约 2 秒自动刷新
- 下一根 K 线开盘成交的无前视 SMA 回测，支持手续费、滑点、资金与持仓核算
- 回测收益、最大回撤、费用、权益曲线和逐笔成交
- FastAPI 认证行情目录、真实 CCXT 行情与强校验回测接口
- React + KLineCharts 的暗色市场与回测工作台
- TradingView 风格绘图：趋势线、水平线、矩形箱体、选择/拖动、删除、撤销/重做与按市场本地保存
- SQLite 账号系统：管理员/普通用户、HttpOnly 会话、CSRF 与角色权限
- 用户可配置当前 CCXT 版本支持的全部交易所；动态凭据表单、服务端整体加密、只读验证与非零余额查询
- 类型化插件注册表
- CCXT 统一交易所适配器：负责 Binance / Gate.io / OKX 的签名、限频、环境切换、只读余额与公开行情

## 精简后的工作流

- **行情图表**：公开行情、历史下载与分页、绘图、指标，以及已保存策略的标注和成交叠加。行情页不维护策略参数或回测执行状态。
  - K 线与报价摘要按所选周期同步读取，不再固定每 5 秒刷新。初次进入、切换市场/周期、手动刷新及页面恢复可见会立即读取；隐藏页面暂停展示轮询，失败或请求忙时短暂退避重试。后台 Paper 调度与历史下载不受影响。
  - 无变化快照不更新 K 线或重建成交/策略叠加；历史修订、缓存裁剪保留原时间锚点的像素位置，缓存重建时丢弃旧窗口的迟到分页。手动刷新保留当前阅读位置，实时末端继续正常跟随。
- **研究回测**：在同一页面搜索与批选策略、分别编辑参数，选择历史任务、按 UTC 日期自动准备数据，或使用最新公共快照；统一设置成本和现货/永续执行模型，再比较结果。
- **策略筛选**：有实际成交且扣费后净收益不为正的已保存结果，可以“停用此亏损配置”。仅在同一用户、市场、周期、版本、参数和执行设置完全匹配时隐藏并排除批量回测；在“已停用配置”中可恢复。实现、历史结果和已有 Paper 不删除，不能据一个配置的亏损推断整个策略无效。
- **策略说明**：已审核的内置版本采用通俗中文说明进出场和主要限制；只改展示，不改交易规则、默认参数或版本。未审核的插件／新版本保留原描述。
- **结果详情**：权益比较使用完整结果；按点、天、月切换 K 线详情时，只分页读取行情并筛选成交与标注，不重新执行完整策略。旧的摘要/局部记录会用其原始配置补全一次详情。已完成历史任务按完整任务区间回测，自动复用必须精确匹配日期，不使用更大的覆盖区间替代。
- **后续操作**：从完整结果加入行情主页；现货结果可带入 Paper Bot，草稿使用结果保存的市场、策略及执行参数，不读取当前编辑器，也不复制历史 K 线。
- **模拟交易**：继续使用独立的持久账本。Sandbox 执行、账户、用户管理与 Hummingbot/vn.py 托管仍保留在现有入口中。

页面使用普通响应式布局，不再保存拖拽面板尺寸。前端回归检查：在 `apps/web` 运行 `npm test` 和 `npm run build`；后端检查仍为 `uv run pytest` 和 `uv run ruff check .`。

## 快速开始

### Windows

已下载便携版的用户可以直接双击 `start.cmd`。首次从源码仓库获取程序时，先安装并登录 GitHub CLI，然后在 PowerShell 中运行：

```powershell
.\update-native.cmd
.\start.cmd
```

### 兼容版 Web 工作台（Ubuntu / Linux 或 Windows）

首次准备工具链（Ubuntu 22.04/24.04，Node.js 版本需满足 `^20.19.0 || >=22.12.0`）：

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
# 使用 NodeSource、nvm 或系统运维方案安装符合上述要求的 Node.js
node --version
npm --version
```

启动项目：

```bash
chmod +x start.sh
./start.sh
```

Windows 的 `start-legacy.cmd` 和 Linux 的 `start.sh` 调用同一个兼容入口；不要用它们启动便携版。脚本会在 `.venv` 缺失时先运行 `uv sync`。也可以手动运行：

```bash
uv sync
uv run quantcanvas-dev
```

首次打开会要求创建第一个管理员，系统没有默认用户名或默认密码。管理员可在“用户管理”中创建普通用户；每个用户在“设置”中配置自己的交易所凭据。

设置页会从已安装的 CCXT 动态读取交易所目录和 `requiredCredentials`，因此可支持 API Key/Secret 以外的 Password/Passphrase、UID、Account ID、Private Key、Wallet Address 等认证方式。OKX 提供 Global、US/AU、EEA 和 Demo；Gate.io 没有现货测试网，其 Testnet 对应期货测试环境。所有验证均通过 CCXT 访问只读余额接口，不会提交订单。

交易所 Secret 使用 Fernet 加密，密码使用 Argon2id 哈希。开发环境会在 `data/.master-key` 自动生成本地加密主密钥；部署服务器时必须通过 Secret Manager 或环境变量固定提供主密钥：

```bash
export QUANTCANVAS_MASTER_KEY='Fernet格式的主密钥'
export QUANTCANVAS_SECURE_COOKIES=1
```

主密钥遗失后，已保存的交易所凭据无法恢复。不要把它提交到 Git，也不要和数据库备份存放在同一位置。

启动器会在缺少 `node_modules` 时自动运行 `npm install`。按 `Ctrl+C` 会同时停止前后端。

如需分别启动：

```bash
uv run uvicorn quantcanvas.api.app:app --reload
cd apps/web
npm install
npm run dev
```

浏览器打开 <http://localhost:5173>。Vite 会把 `/api` 请求代理到 `http://127.0.0.1:8000`。

市场页的“历史数据仓库”可创建 CCXT 公共 K 线后台下载任务；详细的分页、取消、恢复与
部署边界见 [docs/history-downloads.md](docs/history-downloads.md)。当前任务执行器要求后端保持
单个 Uvicorn worker（默认启动脚本即为此配置）。

局域网或远程测试可使用（Windows/Linux 相同）：

```bash
uv run quantcanvas-dev --host 0.0.0.0 --no-browser
```

或者：

```bash
./start.sh --host 0.0.0.0 --no-browser
```

然后访问 `http://服务器IP:5173`。Ubuntu 启用了 UFW 时，还需要按实际网络范围开放开发端口，例如：

```bash
sudo ufw allow from 192.168.0.0/16 to any port 5173 proto tcp
```

不要直接向整个公网开放开发端口。这仍是带自动重载的开发服务；正式公网部署应构建静态前端、使用 systemd/Docker 等进程管理方式，并通过 Nginx/Caddy 提供反向代理、TLS 与鉴权。

### 启动参数

```text
--host HOST          监听地址，默认 127.0.0.1
--api-port PORT      后端端口，默认 8000
--web-port PORT      前端端口，默认 5173
--no-browser         不自动打开浏览器
--no-reload          禁用后端热重载
--skip-install       缺少前端依赖时不自动 npm install
```

只验证领域内核：

```bash
uv run pytest
```

`uv sync` 会根据 `uv.lock` 创建或更新项目的 `.venv`，无需手工运行
`python -m venv` 或 `pip install`。CCXT 是正式依赖，`uv.lock` 固定所有平台使用经过测试的依赖版本。
当前仓库尚未创建首次 Git commit 时，某些终端的 Git 状态插件可能额外打印
`fatal: bad revision 'HEAD'`；这不是 QuantCanvas 服务错误，创建首次 commit 后会自然消失。

## 目录

```text
apps/web                 React/KLineCharts 交互界面
quantcanvas/core         领域对象、已闭合 K 线与多周期同步
quantcanvas/market       行情数据协议
quantcanvas/indicator    指标协议与实现
quantcanvas/strategy     策略生命周期与示例
quantcanvas/backtest     历史事件回放和模拟成交
quantcanvas/portfolio    资金、持仓与权益
connectors               公开行情与统一私有账户适配层
plugin                   策略、指标、连接器注册表
docs                     架构和参考项目说明
_references              外部参考仓库（被 Git 忽略）
```

当前是市场研究、回测、持久化模拟交易与账号设置工作台。私有账户适配器统一提供 `verify()` 与 `balances()`，底层由 CCXT 维护交易所签名、基础限频和响应归一化；凭据验证只调用只读账户接口，不会发送订单。Paper Bot 支持后台行情推进，Sandbox 仅允许手工确认的测试网下单；实盘下单仍关闭。详见 [架构说明](docs/architecture.md)。
