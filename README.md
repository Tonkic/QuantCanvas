# QuantCanvas

当前聚合栈包括 CCXT、TA-Lib、Polars、PyArrow/Parquet、DuckDB、Alembic，并把 Hummingbot 与 vn.py 作为可选受管运行时接入。安装方式、数据布局和运行时配置见 [聚合组件说明](docs/integrations.md)。

策略工作台由后端 catalogue 驱动，当前包含教学用 SMA 交叉、SMC 结构/流动性/Order Block、高低价通道突破、ADX+RSI、Ichimoku Cloud、BB-Keltner Squeeze、OBV-RSI 成交量突破，并支持 Python entry point 与本地策略插件。多个策略可以在同一批闭合 K 线和同一执行参数下并行回测、排序并叠加权益曲线，选中任一结果后可继续查看标注/成交或带入 Paper Bot。SMC 的可量化定义、数据限制与参考边界见 [策略与 SMC 规则](docs/strategies.md)。

QuantCanvas 是一个可组合的量化研究、回测与交易执行工作台。首版骨架把领域模型、策略、回测、组合与外部连接器分开，让同一策略以后可以在历史数据、模拟盘和实盘之间迁移。

## 当前能力

- 统一 `Bar`、`TradeIntent`、`OrderRequest`、`Fill` 等领域对象
- 同步事件总线，以及行情和交易连接器协议
- 指标协议与 SMA 实现
- 策略协议与 SMA 双均线示例策略
- CCXT 公共市场目录、动态现货交易对与交易所支持周期（无需 API Key）
- 交易所、交易对和周期切换，以及 5 秒闭合 K 线自动刷新
- 下一根 K 线开盘成交的无前视 SMA 回测，支持手续费、滑点、资金与持仓核算
- 回测收益、最大回撤、费用、权益曲线和逐笔成交
- FastAPI 认证行情目录、真实 CCXT 行情与强校验回测接口
- React + KLineCharts 的暗色市场与回测工作台
- TradingView 风格绘图：趋势线、水平线、矩形箱体、选择/拖动、删除、撤销/重做与按市场本地保存
- SQLite 账号系统：管理员/普通用户、HttpOnly 会话、CSRF 与角色权限
- 用户可配置当前 CCXT 版本支持的全部交易所；动态凭据表单、服务端整体加密、只读验证与非零余额查询
- 类型化插件注册表
- CCXT 统一交易所适配器：负责 Binance / Gate.io / OKX 的签名、限频、环境切换、只读余额与公开行情

## 快速开始

### Windows

可以直接双击根目录的 `start.cmd`，或者在 PowerShell 中运行：

```powershell
.\start.cmd
```

### Ubuntu / Linux

首次准备工具链（Ubuntu 22.04/24.04，Node.js 需要 20 或更高版本）：

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
# 使用 NodeSource、nvm 或系统运维方案安装 Node.js 20+
node --version
npm --version
```

启动项目：

```bash
chmod +x start.sh
./start.sh
```

Windows 与 Linux 的脚本最终都调用同一个跨平台入口。脚本会在 `.venv` 缺失时先运行 `uv sync`。也可以手动运行：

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
quantcanvas/core         领域对象、事件总线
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

当前是可用的市场研究、回测与账号设置 MVP。私有账户适配器统一提供 `verify()` 与 `balances()`，底层由 CCXT 维护交易所签名、基础限频和响应归一化，再转换为 QuantCanvas 的可用、锁定和总余额；交易所凭据验证只调用只读账户接口，不会发送订单。实盘下单、订单簿、任务队列和运行中 Bot 管理尚未实现，页面不会把这些能力伪装成可用功能。详见 [架构说明](docs/architecture.md)。
