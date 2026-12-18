# ModelHub 新版本地开发与联调

> 当前阶段：新版 React 工作台已接入旧版本地服务的只读状态接口与模型启停接口。它是迁移中的兼容桥接，不代表后端重构已经完成。

## 目录

- `modelhub-ui/`：新版 React + TypeScript + Vite 前端。
- `modelhub-webui/app.py`：当前仍在使用的旧版 Python 服务，负责模型/引擎实际运行、硬件采样和原有业务。
- `modelhub-webui/engines.json`、`models.json`：现有引擎与模型注册表。请勿把机器私有路径或模型权重提交到仓库。

## Windows 开发启动

先开一个 PowerShell 窗口启动当前本地服务：

```powershell
cd .\modelhub-webui
py -3 .\app.py
```

服务默认监听 8901。保持窗口运行。

再开第二个 PowerShell 窗口启动新版界面：

```powershell
cd .\modelhub-ui
npm install
npm run dev
```

打开 Vite 输出的地址（默认 http://127.0.0.1:5173）。

Vite 将 `/api/*` 请求代理到 `http://127.0.0.1:8901`。如果本地服务未启动，新版界面会明确显示连接错误，不会伪造硬件或模型数据。

## 当前已接入

- `GET /api/models`：本机模型清单、文件存在性和可启动状态。
- `GET /api/engines`：引擎登记信息与健康探测。
- `GET /api/hw`：GPU、显存、内存、磁盘等可用采样。
- `GET /api/status`：8080 模型 API、3425 网关及运行模型状态。
- `POST /api/start`、`POST /api/stop`：复用当前引擎生命周期入口。

## 安全与数据边界

- 新版界面当前不会迁移、覆盖或删除任何旧数据。
- 不会自动停止已存在的模型进程或 3425 网关。
- 不要在 Git 中提交真实 API Key、HF Token、聊天数据或机器专属配置。
- 现有 Python 服务仍有历史安全与架构问题；目前仅用于本机开发联调，不应将其端口暴露到公网或不可信局域网。
- 这条开发代理仅为过渡方案。正式桌面版必须改为受限本机 IPC/认证通道，并完成默认 loopback、安全启动与数据迁移验收。

## 已知未完成

模型启动/停止暂时仍由旧版 Python 业务层执行；新版的下载、对话、Agent、工作流、设置、迁移向导、Tauri 静态资源加载与 Windows 安装包还未完成。请把当前 UI 视为可联调开发版本，而非可发布产品。
