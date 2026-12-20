# ModelHub 知识库（方案与研究记录）

> 用途：对抗上下文限制。任何新会话/新模型先读本文件恢复状态。
> 规则：每完成一块工作，实时追加「工作日志」；每个新方案先写进「方案库」再动手。
> 约定：版本线从 **1.0.0** 开始（2026-12-19 起）。
>
> **KB 储存器**（`kb.py`，已就绪）：结构化条目存 `kb\entries.jsonl`，用法：
> - 存条目：`py -3 kb.py add "标题" -c 方案 -t 标签1,标签2 --file 正文.md`（或 stdin 喂正文）
> - 查：`py -3 kb.py search 关键词 [-c 分类] [-t 标签]`；`list` / `show <id>` / `tags`
> - 维护：`del <id>`；`export [文件.md]` 全量导出 Markdown（按分类分组）
> - 分工：KB.md 记「当前状态+决策」，kb.py 记「历史条目」，export 可还原全文。

---

## 一、项目全景（架构现状）

```
D:\ModelHub\
├─ webui\                  ← 唯一真源：app.py(3190行/209KB) + engines.json + models.json + 运行态数据
├─ modelhub-webui\         ← 旧副本（已废弃，与 webui 同步一致，仅作历史保留）
├─ modelhub-tauri\         ← 桌面壳：Tauri2 (Rust) + scripts\sync-webui.mjs + webui-bundle\
├─ ModelHub.exe            ← 旧 PyInstaller 产物（非 Tauri 壳）
├─ scripts\ tools\ data\   ← 工具脚本 / 构建工具 / 跑分数据
└─ AI-Models\ PolyStrata\ basalt\ llama\ model\ ...  ← 模型与引擎（.gitignore 排除，不入库）
```

- **运行架构**：ModelHub.exe (Tauri 壳) → pythonw 无黑窗拉起 webui\app.py → WebView 开 http://127.0.0.1:8901
- **后端**：纯 stdlib `ThreadingHTTPServer` 单文件，45 个 API；配置外置 engines.json / models.json
- **计划任务**：`ModelHubWebUI`（登录时 pythonw 拉起 webui\app.py，8901）
- **部署**：`webui\deploy.ps1`（备份→装计划任务→清 8901→验证）；`build-tauri.bat`（本地打包，日志→tauri-build.log）

## 二、已完成工作（2026-12-19）

1. **完整性审计**：发现配置源分裂、无 git、无测试、构建产物过期（安装包比源码旧 19h）、app.py 单文件过载。
2. **配置源统一**：`modelhub-tauri\scripts\sync-webui.mjs` 与 README 改为以 `webui\` 为唯一源；三处副本（webui / modelhub-webui / webui-bundle）哈希已一致。
3. **BOM 隐藏 bug 修复**：后端 `load_json` 用 `encoding="utf-8"` 读带 BOM 的 models.json 会静默回退成 0 模型。
   - 修复：sync 脚本同步时自动剥 BOM；三份 models.json 从干净备份 `models.json.bak-basalt090-20261219-200436` 恢复（10 模型，UTF-8 无 BOM）。
   - 损坏原件备份为 `*.bak-corrupt-20261219-212724`。后端 /api/models 已验证返回 10 条。
4. **git 初始化**：根目录 `git init`（分支 main），`.gitignore` 排除模型/引擎/日志/bak/运行态数据/敏感文件（pass.txt、wifi-*、cd_* 等）。待入库约 70 个文件，**尚未 commit，尚未建远程仓库**。
5. **版本升级进行中**：Cargo.toml 已改 1.0.0；package.json / tauri.conf.json / Cargo.lock 版本号、updater 集成未完成。

## 三、已发现未修复的问题（按优先级）

| # | 问题 | 位置 | 风险 |
|---|------|------|------|
| P0 | 后端绑 0.0.0.0:8901 + 防火墙规则放行 Domain/Private/Public + **无任何入站鉴权**，同网段可裸调 45 个 API（含 taskkill/删文件/下载） | webui\app.py:3230；防火墙规则 "ModelHub WebUI 8901" | 局域网任意人远程控制 |
| P1 | `load_json` 静默吞异常回退空表（这次 BOM 事故的根因），应改 utf-8-sig + 失败写 error.log | webui\app.py:17-25 | 数据损坏无声扩散 |
| P1 | JSON 写入无原子性（直接覆盖写），断电/并发可致文件损坏 | webui\app.py:30/41 | 再出 models.json 事故 |
| P2 | 桌面壳依赖用户机有 pythonw，普通用户装不了 | modelhub-tauri\src-tauri\src\main.rs | 无法分发 |
| P2 | 无自动更新通道；无崩溃上报（pythonw 无控制台只有 error.log） | — | 迭代无法触达用户 |
| P3 | app.py 单文件 3190 行；无测试 | webui\app.py | 维护成本 |

## 四、方案库

### 方案 A：安全收口（P0，商业化前置）
1. 默认绑定 `127.0.0.1`；仅当设置 `api_lan=true` 时绑 `0.0.0.0`，且此时强制要求共享 token（环境变量或 settings 生成随机 token）。
2. `do_GET/do_POST` 入口统一中间件：非本机来源 + 无 token → 401；危险操作（taskkill/import/remove）加二次确认。
3. 防火墙规则收窄：删 Public profile，RemoteIP 限本地子网（192.168.0.0/24）。

### 方案 B：v1.0.0 发布流水线（当前主线）
**目标链路：GitHub 私有仓库 → Actions 自动构建 → Release 挂 latest.json + 安装包 → 客户端启动/定时嗅探 → 托盘提示更新。**

1. **仓库**：GitHub 建私有仓 `modelhub`（gh CLI 未装，需用户网页建仓或装 gh；建议私有，因为含内部调优数据）。
2. **CI**：`.github\workflows\build.yml` — windows-latest，Node 22 + Rust stable + MSVC，步骤：`npm ci` → `npm run sync` → `tauri build` → 产出 NSIS 安装包 + 签名用占位（先不签名，用 updater 的 minVersionDuration 兜底）。
3. **更新清单**：Tauri updater v2 标准 `latest.json`（URL/平台/version/body/signature/pubkey），CI 发布 Release 时生成并上传；keypair 用 `npm run tauri signer generate` 生成，**私钥只进 GitHub Secrets，绝不入库**。
4. **客户端**：`tauri-plugin-updater` + `tauri-plugin-process` 已加进 Cargo.toml；main.rs 注册插件；启动 5s 后 + 每 6h 检查 endpoint（先指 GitHub Releases latest.json，后续可换自建 CDN/gh-proxy 加速国内访问）；发现新版 → 托盘气泡提示 + 菜单「下载更新」，下载完调 plugin_process restart。
5. **版本纪律**：tag `vX.Y.Z` 触发构建；Cargo.toml / package.json / tauri.conf.json 三处版本由 CI 用 `jq`/脚本统一从 tag 注入，避免手改漏改。

### 方案 C：商业化路线（前次讨论结论）
- 定位：「中文本地大模型一键中心」——聚合下载 + 引擎矩阵自动调优（9850X3D 实测参数库是核心资产）。
- 红线：无审查模型不进付费分发链路；付费点与模型内容解耦（卖加速/修复/配置库/服务）。
- 免费：模型管理/引擎启动/聊天/单线程下载。会员 99/年或 299/终身：多线程加速、断点修复、专家配置云下发、多机管理。
- 前置依赖：方案 A（安全）+ 方案 B（发布通道）+ Python 依赖消除（PyInstaller 打后端进 NSIS，webui\build_exe.ps1 已有雏形）。

### 方案 D：后端工程化（P1，商业化后做）
1. `load_json/load_data` 改 `utf-8-sig` + 失败写 error.log + 启动时自检所有 JSON 可解析。
2. `save()` 改原子写：临时文件 → os.replace；写前自动保留最近 5 份滚动备份。
3. app.py 拆包：`server.py`(路由) / `api_*.py`(端点) / `static\`(HTML/CSS/JS 从内联抽出)；保持 stdlib 零依赖不变。
4. 最小冒烟测试：起服务 → /api/status → /api/models 数量>0 → /api/engines → 关掉。

## 五、待用户决策

1. GitHub 仓库名与可见性（建议私有 `modelhub`）；由你网页建仓后给我 remote 地址，还是装 gh CLI 我来建？
2. updater endpoint：直接用 GitHub Releases（国内慢但零成本）还是后续加 gh-proxy/自建中转？
3. 是否现在做方案 A 安全收口（改动小、收益大，建议做）。
4. Windows 代码签名证书：暂不签名（用户会遇到 SmartScreen 警告）还是购买？影响 updater 体验。

## 五-A、待办清单（可执行，按序）

- [ ] A1 安全收口：app.py 绑定 127.0.0.1 默认 + api_lan 门控 + token 校验中间件
- [ ] A2 防火墙规则收窄（删 Public，RemoteIP 限本地子网）
- [ ] B1 三处版本号统一 1.0.0（package.json / tauri.conf.json / Cargo.lock 经 cargo 更新）
- [ ] B2 main.rs 集成 updater：注册插件 + capabilities 加权限 + 托盘检查更新
- [ ] B3 本地 cargo build 验证 1.0.0 编译通过（含 updater 插件下载）
- [ ] B4 .github/workflows/build.yml + CI 生成 latest.json + Release 上传
- [ ] B5 git 首次 commit（70 文件）+ 建远程 + push
- [ ] D1 load_json 改 utf-8-sig + 失败记日志
- [ ] D2 save() 原子写 + 滚动备份
- [ ] D3 冒烟测试脚本

## 六、工作日志（倒序追加）

- 2026-12-20 16:3x v2.0 代码级架构审计完成（对应蓝图 Phase 0），报告 `docs\v2-audit-report.md`。AST 实测：3536 行 / 118 函数 / 30 模块级变量 / **47 路由**（GET 18+POST 29，纠正此前 42 的误记）/ 8 线程启动点 / 15 处 subprocess。关键发现：①settings/MODELS/ENGINES 写操作无锁（仅 3 把锁，ThreadingHTTPServer 下有竞态）②**skills.json 是死文件**（代码不读，技能实存 settings.skills）③进程管理内联在业务函数、无 Runtime 层④引擎差异散落无 Adapter 抽象⑤路由数 47≠蓝图假设 42。产出 47 路由→Controller/Service 映射表 + 函数级迁移清单（Phase 0-3）。建议引擎更新系统（12-20 新增）作为 Phase 2 首个拆分试点。
- 2026-12-20 16:0x 引擎更新系统落地（webui\app.py，已同步 modelhub-webui\）：engines.json 加 github/version 字段（basalt=jesdga95/basalt、strata=Niko1221/Strata、llama.cpp=ggml-org/llama.cpp+prerelease:true）；GitHub Releases 探测（缓存 24h、失败不缓存、gh_token 提额、3 次重试）+ 每日自动检查线程；更新走下载队列，zip 同名覆盖/exe 静默安装；设置页引擎列表加版本徽章、检查更新/更新/配置按钮；新增 /api/enginecheck、/api/engineupdate、/api/engines/edit。离线单测 7 项全过 + HTTP 冒烟通过。注意：本机 IP 已耗尽 GitHub 匿名限额（60/h），日常够用，撞限流时填 github_token。
- 2026-12-20 15:5x 整理项目架构成文 `ARCHITECTURE.md`（运行拓扑/目录地图/配置源/app.py 分层/引擎更新系统/构建部署/风险路线），取代本文「一、项目全景」的过期快照职责。

- 2026-12-19 21:44 modelhub-kb 已 git init（main，root-commit 20fa9bf，10 文件）+ 打 v1.0.0 标签；主仓库 .gitignore 排除 modelhub-kb/（独立仓库）。待办：用户在 GitHub 建仓 modelhub-kb（公开/MIT）后 `git remote add origin <url> && git push -u origin main --tags`，CI 自动跑。
- 2026-12-19 21:43 MiniKB 设计规格成文（modelhub-kb\DESIGN.md：五原则/Schema/模块契约/检索算法/错误约定/测试矩阵/发布工程）；顺手修复缺陷#1（坏行计数提示）#2（标签独立计分）并补 2 用例（共 16 过）；补齐 CI（test.yml 三平台矩阵 + release.yml tag 校验发版）、CHANGELOG.md、.gitignore。modelhub-kb\ 现为完整可发布形态，等用户建仓推送。
- 2026-12-19 21:40 MiniKB 测试补齐：tests\test_kb.py 15 用例全过（增删查/坏行容错/滚动备份/BOM 兼容/GBK 控制台/导出/INIT）；顺手修了 search 空关键词过滤语义与 __doc__ 在 -OO 下为 None 的问题；kb.py 已同步回主项目。发布前剩余项：CI workflow + tag 发版（PLAN 第 5 节）。
- 2026-12-19 21:36 MiniKB 方案成文（modelhub-kb\PLAN.md）：v1.0 已实现（init/MINIKB_HOME/单文件），v1.1 计划 edit/link/stats，v1.2 计划 git sync/只读 serve；发布仓库定名 modelhub-kb（公开 MIT），Release 产物=源码 zip+单文件+可选 exe；发布目录 modelhub-kb\ 已建（kb.py/README/LICENSE/PLAN）。
- 2026-12-19 21:4x 建立本知识库；Cargo.toml 升 1.0.0 + 加 updater/process 插件依赖（待编译验证）。
- 2026-12-19 21:3x git init 完成（main 分支），.gitignore 两轮收紧（70 文件待入库，无敏感项），尚未 commit。
- 2026-12-19 21:0x 修复 models.json BOM+乱码损坏，恢复 10 模型；sync 脚本防复发；配置源统一到 webui\。
- 2026-12-19 20:3x 完整性审计；发现 P0 无鉴权 + 全网卡暴露问题。
