# ModelHub 主体联调与 Windows 验收

## 本地开发（Windows PowerShell）

1. 安装 Python 3.12+、Node.js 20+、Rust stable、Visual Studio C++ Build Tools 和 WebView2 Runtime。
2. 在仓库根目录执行：
   \`\`\`powershell
   py -3.12 -m venv .venv
   .\\.venv\\Scripts\\Activate.ps1
   pip install -r .\\modelhub-webui\\requirements.txt
   \`\`\`
3. 启动 FastAPI（终端 1）：
   \`\`\`powershell
   cd .\\modelhub-webui
   py -3.12 -m uvicorn modelhub_core.api:app --host 127.0.0.1 --port 8902
   \`\`\`
4. 启动前端（终端 2）：
   \`\`\`powershell
   cd .\\modelhub-ui
   npm install
   npm run dev
   \`\`\`
5. 打开 Vite 显示的 127.0.0.1 地址。健康检查为 http://127.0.0.1:8902/api/health。

## 数据迁移保证

首次启动 API 时在 Windows %LOCALAPPDATA%\\ModelHub\\data（可用 MODELHUB_DATA 覆盖）创建 modelhub.sqlite3，并以幂等方式只读导入 models.json、engines.json 和现有 chats.json。原 JSON 文件不会被覆盖或删除；模型权重不复制、不移动。下载器仍使用既有分段 .part 文件与 dl_state.json，保留旧版续传状态。首次迁移前建议自行备份整个 ModelHub 配置目录。若旧版聊天数据不在默认程序目录，请先将 MODELHUB_DATA 指向旧版数据目录后再首次启动迁移。

## Windows 桌面包

在仓库根目录：
\`\`\`powershell
cd .\\modelhub-ui
npm install
cd ..\\modelhub-tauri
npm install
npm run build
\`\`\`
脚本先构建 React，再将 FastAPI/Python 模块复制到 Tauri 资源目录，最后由 Tauri 生成 NSIS 安装包。桌面壳启动 127.0.0.1:8902，Python 依赖需要在验收机安装（pip install -r modelhub-webui/requirements.txt）；目前尚未将 Python 解释器及依赖打包进安装程序。

## 验收清单

- [ ] 安装后启动桌面程序，首页健康状态连接 8902。
- [ ] 模型库读取 models.json；文件路径与权重文件时间戳保持不变。
- [ ] Basalt SC117 极速/长上下文配置启动参数、配置文件名和上下文值一致。
- [ ] Strata Compact/Balanced/Ultra 的 --context、--kv、--vision、--ple、--effort 等参数一致。
- [ ] 启动、切换、停止模型后检查现有 8080 API；不应误停用户自行启动的外部服务。
- [ ] 下载一个小型公开模型文件，暂停后继续，确认 .part/分片续传。
- [ ] 对话新建、发送、删除会话，重启后历史仍在 SQLite。
- [ ] 关闭桌面窗口应最小化到托盘；退出桌面壳不应主动停止模型或 3425 网关。
- [ ] 升级前备份配置目录；安装新版后确认旧 JSON 和权重仍在，回滚旧版后数据仍可读取。

## 当前限制

FastAPI 是新 API 门面，但模型生命周期与下载执行暂由旧运行时服务提供，保证专有启动参数和下载续传不回归。Agent、工作流、设置完整迁移、安装包内嵌 Python runtime、Windows 实机回归仍未完成。Tauri IPC 当前提供后端健康与 API 地址命令；业务数据仍通过受限 loopback HTTP API 访问。


## 本轮补充迁移

- SQLite schema v3 增加 app_state JSON 文档表；首次启动幂等导入 settings/state/downloads/agents/skills/schedules 快照，源 JSON 只读保留。
- 新 API 的设置、Agent、技能、工作流写入 SQLite，并同步旧 JSON 兼容副本；下载队列继续交由旧下载器执行，SQLite 保存任务快照。
- loopback API 使用安装级随机令牌（data/api.token）；桌面端通过受限 Tauri command 读取令牌，开发模式仅允许 localhost Vite Origin 获取 bootstrap token。
- Windows 桌面构建阶段将 Python 安装运行时及 API 依赖暂存到安装资源，目标是无需用户预装 Python。升级前仍建议备份 %LOCALAPPDATA%\\ModelHub\\data。
