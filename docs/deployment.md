# 启动和部署 QuantCanvas

选择所需的运行方式。只做本地研究时不需要启动服务。所有示例都从仓库根目录运行。

| 任务 | Windows | Linux | 入口 |
| --- | --- | --- | --- |
| 本地研究 | `start.cmd` 或 `start-desktop.cmd` | 需另备 Linux 程序 | [原生窗口](native-desktop.md) |
| 轻量管理和 Rust 模拟盘 | `start-remote.cmd` | 需另备 Linux 程序 | 本机 `/remote` |
| 旧版 Web 工作台 | `start-legacy.cmd` | `./start.sh` | 兼容版 `/` |

> [!IMPORTANT]
> 旧版部署前，按 [检查 SQLite 运行库](storage.md#检查-sqlite-运行库) 核对 Python 实际加载的版本。独立模式不使用 Python。两个 SQLite 数据库应放在本机磁盘上。

## 在本机使用管理端

1. 按 [云端构建和更新](portable.md) 安装 Windows 便携版。无需 uv、Node.js 或 Rust 工具链。
2. 运行 `start-remote.cmd`，浏览器会自动打开 `http://127.0.0.1:8010/remote`。可用 `QUANTCANVAS_NATIVE_PORT` 指定端口。只使用控制台显示的本机地址。
3. 创建首个管理员，或用已有账号登录。依次选择 **新建现货模拟盘**、市场和策略。选择 **创建模拟盘**，确认新运行显示为已停止。
4. 选择 **启动**。Rust 服务按市场合并请求，每轮结束后等待 30 秒。首批已闭合 K 线只预热到最后一根，不补造历史成交。管理端每 10 秒刷新，隐藏页面时暂停。关闭浏览器不停止后台运行。
5. 选择 **查看成交** 检查成交记录。选择 **停止** 暂停运行；再次启动尝试从上次时间戳追平，不清空持仓。旧版账本请在兼容版 Web 中查看。
6. 在启动器窗口按 Ctrl+C 停止服务。退出登录只撤销会话，不会停止后台任务。

> [!IMPORTANT]
> 新账本只支持 Rust 目录中的现货策略。旧版 Python Paper 和 Sandbox 仍由 Python 服务处理。原生服务没有私有交易所下单接口，Sandbox 仍要求手动确认测试环境。不要同时把两个账本当作同一个运行。

## 在 Ubuntu 上部署兼容版

以下示例假设工作目录为 `/opt/quantcanvas`，服务用户为 `quantcanvas`，使用本地磁盘和独立 HTTPS 域名。不要将 Vite 或应用端口直接暴露到公网。

1. 使用完整兼容版源码、配置和迁移文件，并从可信的 Linux 构建环境提供匹配的 Linux 服务程序、Web 静态资源和兼容版依赖。当前便携包仅支持 Windows x64，不能当成 Linux 部署包。

2. 参考 `deploy/quantcanvas.env.example` 在仓库外配置 Python API。使用稳定的 Fernet 主密钥和安全 Cookie。让两个服务使用同一个 `QUANTCANVAS_DATA_DIR`，默认 `/opt/quantcanvas/data`。如果配置 `QUANTCANVAS_HISTORY_DIR`，在两个服务中使用同一个绝对路径。不要向 Rust 服务配置主密钥。
3. 检查 `deploy/quantcanvas-api.service` 的 uv 路径和 `deploy/quantcanvas-native.service` 的工作目录。保证服务用户能写数据目录。先启动 Python API 以初始化用户库，再启动 Rust 服务。各运行一个实例。不要复制第二个调度器。
4. 将 `deploy/Caddyfile.example` 中的示例域名改为部署域名。`/api/native/*` 必须先路由到 `127.0.0.1:8010`，其他 `/api/*` 到 `127.0.0.1:8000`，页面从 `apps/web/dist` 提供。若修改端口，同时修改反向代理。将首次管理员初始化限制在受信网络。
5. 检查 `/api/native/health` 返回 `live_orders: false`，未登录访问 `/api/native/paper` 返回 401。登录后再打开 `/remote`。健康检查只代表进程可用，不验证上游行情或用户库。

## 恢复和回退

- 停止两个服务后，将 `quantcanvas.db`、`native-paper.db`、各自尚存的 WAL 文件及行情目录作为同一套数据备份。主密钥分开保管。不能将不同安装的用户库与原生账本拼接：两者通过用户 ID 关联。
- 新服务启动后自动恢复标记为运行中的任务。从检查点继续，不重新执行已入账的策略。`Gap` 表示行情不连续，`Conflict` 表示边界 K 线与已存事实不一致。先停止该运行并保留账本。若上游窗口无法覆盖缺口，创建独立新运行，不要删除或跳过历史记录。
- 回退时先停止 Rust 服务并保留 `native-paper.db`。恢复原有 Web 构建和 Python 服务，访问 `/`。没有自动降级或双写，旧版不会读取原生账本。恢复新版时需匹配账本版本。

参阅 [备份和验证恢复副本](storage.md#备份和验证恢复副本)、[原生服务接口](native-api.md) 和 [架构说明](architecture.md)。
