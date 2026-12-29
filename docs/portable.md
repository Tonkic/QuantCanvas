# 下载和更新 Windows 便携版

Windows x64 便携版使用两个 Rust 程序。研究工作台和本机模拟盘可以分别运行，不需要安装 Rust、Python、Node.js 或数据库服务器。浏览器页面作为静态资源嵌入服务器。便携版不含私有交易所下单功能。

## 首次获取

- **已下载便携包**：解压到可写目录，双击 `start.cmd`。不要在 ZIP 预览中直接启动。`start-remote.cmd` 会打开本地浏览器，并在控制台显示访问地址。
- **已检出源码**：切换到 `native/cloud` 分支，安装 GitHub CLI 并执行 `gh auth login`，在项目根目录运行 `update-native.cmd`。启动时不需要 GitHub 登录，也不会自动联网更新或调用 Cargo。
- **手动获取**：登录 GitHub 后，在 `Tonkic/QuantCanvas` 的 **Actions** 中打开 **QuantCanvas Windows portable**，确认来源分支和提交，下载成功运行下的 `QuantCanvas-windows-x64`。请勿信任来自其他分支或陌生仓库的可执行文件。

| 任务 | 命令 |
| --- | --- |
| 本地回测和图表 | `start.cmd` 或 `start-desktop.cmd` |
| 管理现货模拟盘 | `start-remote.cmd` |
| 读取当前已安装版本 | `Get-Content .\runtime\commit.txt` |
| 安装最近一次成功推送生成的程序 | `update-native.cmd` |
| 安装指定的成功构建 | `update-native.cmd -RunId 运行编号` |

## 使用行情和账户

- [研究工作台](native-desktop.md) 默认只读加载已有行情。连接公开行情后，可选择 **保存近期行情**。命令行示例：`start.cmd --save-recent kraken BTC/USD 1m`。仅获取交易所返回的近期窗口，不会补造或自动填平更早的缺口。若同一根 K 线的价格或交易量不一致，会停止合并并保留旧文件。
- [本机管理端](native-api.md) 使用 `127.0.0.1:8010/remote`，可通过 `QUANTCANVAS_NATIVE_PORT` 改端口。无账号时创建首位管理员；已有用户沿用原账户。只允许本机同源访问，不能作为公网管理端。退出登录不停止自动运行，按 Ctrl+C 停止服务。不要让多个实例共同调度同一账本。
- 程序与数据分离。更新只替换 `runtime`，不要把自定义文件放在该目录。换目录或回退前先阅读[备份说明](storage.md)。如果用户库缺失而账本非空，先恢复配套的用户库，不要删除账本重新开户。

## 发布、验证与回退

1. 仅推送经审查的 Rust 源码、锁文件、启动脚本和工作流。推送到 `native/cloud` 或已合入工作流的 `main` 且命中路径规则时，GitHub Actions 在 Windows 上按 `Cargo.lock` 编译并执行 Rust 离线测试、Clippy、登录和模拟盘冒烟检查。构建产物保留 30 天，未发布为永久 Release。
2. 关闭本机两个程序后运行更新器。默认从 `native/cloud` 下载，也可指定 `-Branch main`。更新器检查工作流、来源、成功状态、压缩包大小、GitHub 提供的 SHA-256 和包内提交号，只提取两份 EXE 和 `commit.txt`，不会覆盖脚本或业务数据。校验不等于 Windows 代码签名。
3. 如需回退，先备份数据库，然后指定旧的成功运行编号。产物过期后需在 GitHub 重新构建，必要时使用对应版本的数据备份。若需更新脚本本身，请另行同步经审核的源码或完整便携包。

> [!NOTE]
> 原有 27 个内置策略已提供 Rust 实现。旧版完整 Web、Python 插件、任意区间 CCXT 下载、交易所账户和 Sandbox 尚未全部移植。`start-legacy.cmd` 仅存在于源码仓库，会恢复旧版开发依赖，不属于便携版。
