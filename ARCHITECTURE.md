# ModelHub 项目架构

> 更新：2026-12-20 · 依据当前代码实测整理（app.py 3536 行 / 47 个路由）
> 状态快照类信息（决策、待办、历史）见 `KB.md` 与 `kb\entries.jsonl`，本文只写「架构是什么」。

---

## 一、一句话架构

**Tauri2 桌面壳（可选）→ pythonw 无黑窗拉起纯 stdlib 的 `webui\app.py`（8901 单文件后端+内联前端）→ WebView/浏览器使用。**
模型由 app.py 通过各推理引擎（Basalt / Strata / llama.cpp / 远程 Magnitude / ComfyUI）启动，全部数据落在本机。

## 二、运行拓扑

```
┌─ 桌面壳（三选一，都指向同一后端）────────────────────────────┐
│ ModelHub.exe（Tauri2/Rust，modelhub-tauri\src-tauri）        │
│   main.rs：找 pythonw → spawn app.py → WebView 开 8901      │
│   依赖 tauri-plugin-{single-instance,updater,process}        │
│ webui\ModelHub.py（旧 PyInstaller 启动器，根目录 ModelHub.exe │
│   即其产物；职责同 Tauri 壳：确保 8901 在跑 + 开浏览器）      │
│ 计划任务 ModelHubWebUI（登录时 pythonw 直接拉起，无壳）       │
└──────────────┬──────────────────────────────────────────────┘
               ▼
   webui\app.py  ThreadingHTTPServer :8901（MODELHUB_PORT 可覆盖）
   ├─ 内联单页前端（HTML r""" 变量，~5.2 万字符 JS，无构建步骤）
   ├─ 47 个 API 路由（do_GET/do_POST 平铺分发）
   ├─ 后台线程：dl_watch（崩溃自动重启巡检）
   │            engine_check_worker（每日引擎更新检查，2026-12-20 新增）
   │            run_job 池（下载/安装/转换/引擎更新，断点续传）
   └─ 启动各引擎进程（子进程，API 默认 :8080）
               ▼
┌─ 引擎矩阵（engines.json 注册表）─────────────────────────────┐
│ basalt     Basalt v0.7.3（NVFP4 专家分层，最快）:8080         │
│ strata     Strata（专家分层加速包）:8080                      │
│ llama.cpp  GGUF 通用引擎（CUDA bat 启动）:8080                │
│ magnitude  Mac mini 远程 Magnitude :10100（模型>显存时用）    │
│ comfyui    ComfyUI 画图/视频 :8188（external，自动探测）      │
└──────────────────────────────────────────────────────────────┘
另有：3425 = magpie 网关（Hermes 后端，与模型文件无关，勿停）
```

## 三、目录地图

### 代码（入库）

| 路径 | 角色 |
|---|---|
| `webui\` | **唯一真源**。app.py（后端+内联前端）+ engines/models/settings 等 JSON + 运行态数据（chats/dl_state/schedules/skills/agent/state.json、error.log） |
| `modelhub-webui\` | 旧副本，已废弃但与 webui 保持同步（历史保留；改动须两处同改） |
| `modelhub-tauri\` | Tauri2 桌面壳：`src-tauri\`（Rust main.rs）、`scripts\sync-webui.mjs`（构建前把 webui 三件套同步进 `webui-bundle\`，顺带剥 BOM）、`package.json` |
| `kb.py` + `kb\` | MiniKB 知识库工具（entries.jsonl 存储）；`modelhub-kb\` 是其独立发布仓库（git init，v1.0.0，主仓 .gitignore 排除） |
| `scripts\` `tools\` | 工具脚本（模型 JSON 诊断/BOM 修复等）/ 构建用便携 Node |
| `official-bench\` | 跑分脚本与日志 |
| `.github\`（计划中） | CI：Tauri 构建 + updater latest.json（KB 方案 B，未落地） |

### 模型与引擎（.gitignore 排除，不入库）

| 路径 | 内容 |
|---|---|
| `AI-Models\models\` | Basalt 配置包（sc117 / shockem / official）+ bench/image |
| `AI-Models\Strata-main\` | Strata 源码（git clone，自带 UPDATE.bat） |
| `model\` | GGUF/strata 模型主目录（16 项）+ PLE/Vision/MTP 必需组件 |
| `llama\` | llama.cpp + 各模型启动 bat；`llama_release\` LlamaLocal |
| `basalt\` | Basalt 引擎多版本并存（v0.7.3 / v0.9.0 / v0.10.0-windows-x64）+ archive 调优记录 |
| `Strata-Models\` `PolyStrata\` `StrataTest\` | Strata 打包/测试残留 |
| `checkpoints\` `hf\` `ollama\` `mini\` `mini-dev\` `ngrok-ui\` `window-profile\` | 历史/辅助目录（mini 系为旧版程序，ngrok-ui 为内网穿透 UI 试验） |

### 根目录散件

`ModelHub.exe`（旧 PyInstaller 产物）+ 各时间戳 .bak；`build-tauri.bat` / `build2.bat`（本地 Tauri 打包，vcvars64 + npmmirror）；`deploy` 在 `webui\deploy.ps1`。

## 四、配置与数据源

**优先级链：代码内 DEFAULT_SETTINGS ← `settings.json`（用户改）← 每次启动合并。**

| 文件 | 位置 | 内容 |
|---|---|---|
| `engines.json` | BASE（代码旁） | 引擎注册表：id/name/kind/path/port/health/**github/version**（2026-12-20 新增后两项） |
| `models.json` | BASE | 模型注册表（10 模型：cmd/file/size/speed/ctx…） |
| `settings.json` | BASE | 全局设置（端口/主题/下载/告警阈值/engine_paths 覆盖等） |
| `state.json` `chats.json` `dl_state.json` `schedules.json` `skills.json` `agent.json` | DATA | 运行态（DATA=BASE，可用 MODELHUB_DATA 重定向） |
| `engine_check.json` | DATA | 引擎更新检查缓存（24h TTL，2026-12-20 新增） |
| `error.log` `tunnel-manager.log` | DATA | pythonw 无控制台，异常必须落盘 |

读写约定（现状，非理想）：`load_json/load_data` 静默吞异常回退默认值；`save/save_data` 直接覆盖写（无原子性）。已知风险见 KB 方案 D。
副本同步纪律：**webui\ 为真源**；modelhub-webui\ 手动同步；Tauri 打包经 sync-webui.mjs 自动同步进 webui-bundle\。

## 五、app.py 内部分层（单文件，按注释分节）

```
1. 常量与 JSON 读写        load/save/log_exc/port_open          (~L1-50)
2. ComfyUI 模型下载        img_* / COMFY_SUBDIR                 (~L56-88)
3. 启动状态与设置          _load_state / DEFAULT_SETTINGS       (~L89-145)
4. 硬件探测与调度          hw() / placement() 显存-内存判定       (~L150-500)
5. 模型生命周期            start_model/stop_model/chat(_stream)  (~L500-680)
6. HF/下载基础设施          hf_base(镜像自选)/dl_proxy/分段下载     (~L686-1040)
7. 任务系统                dl_add/retry/pause/cancel + run_job 分发
                           kind: download | engine | engine_update
                                 | comfyui | convert
8. 引擎更新系统（新）       gh_get_json/engine_check_*/engine_update
                           /run_engine_update/engine_upsert      (~L1060-1330)
9. 业务模块                chats / skills / agent / schedules
                           / push / gateway(3425) / import_gguf
10. HTML 内联前端          HTML = r"""..."""（导航 11 页 + JS）   (~L2039-3300)
11. HTTP 处理器            H(BaseHTTPRequestHandler) 47 路由     (~L3300-3530)
12. main                   dl_rescan + dl_watch + engine_check_worker
```

## 六、引擎更新系统（2026-12-20 新增）

- **源**：engines.json 每引擎配 `github: owner/repo`（llama.cpp 另需 `prerelease: true`，它只发 b 构建号）；远程/外接引擎不更新只探测在线。
- **检查**：GitHub Releases API（匿名 60/h 限额，settings.github_token 可提到 5000/h；gh_get_json 带 3 次重试）；结果缓存 engine_check.json 24h，失败不缓存；手动「检查更新」按钮 + engine_check_worker 每日自动。
- **资产选择**：windows-x64 zip 优先 → 无 zip 退 exe 安装器（Strata 只发 exe）；可加 github_prefix 代理前缀。
- **落地**：走现有下载队列（分段断点续传）；zip 剥顶层目录后**同名覆盖**引擎目录（包外用户文件保留）；exe 静默安装（/S /norestart）。更新完成回写 engines.json 的 version 与 settings.engine_paths。
- **版本比较**：_vkey 区分语义版本系列与 b 构建号系列，互不比较。

## 七、构建与部署

| 场景 | 命令/脚本 | 说明 |
|---|---|---|
| 开发热改 | 直接改 `webui\app.py` → 重启计划任务 | deploy.ps1：备份→装 ModelHubWebUI 任务→清 8901→验证 |
| Web 版部署 | `webui\deploy.ps1` | pythonw 无黑窗；崩溃 RestartCount=3 |
| 桌面版打包 | `build-tauri.bat`（或 build2.bat 前台看输出） | sync-webui.mjs → webui-bundle → cargo/tauri build；日志 tauri-build.log |
| 旧版 exe | `webui\build_exe.ps1`（PyInstaller，雏形） | 根目录 ModelHub.exe 即此路线产物，已落后 |
| 发布流水线 | 未落地 | KB 方案 B：GitHub Actions → Release + updater latest.json；Cargo.toml 已 1.0.0 并加 updater/process 插件依赖（未编译验证） |

## 八、已知风险与路线图（详见 KB.md）

- **P0 安全**：后端绑 0.0.0.0:8901 无鉴权（同网段可裸调 47 API）→ 方案 A 收口未做。
- **P1 数据**：load_json 吞异常 + save 无原子写（曾致 models.json BOM 事故，2026-12-19 已修复数据）。
- **P2 分发**：桌面壳依赖用户机有 pythonw；无自动更新通道。
- **P3 工程**：app.py 单文件 3536 行、无测试；拆包方案 D 未做。
- git：主仓已 init（main），**尚未首次 commit**；modelhub-kb 独立仓待推送。