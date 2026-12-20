# ModelHub v2.0 代码级架构审计报告

> 审计日期：2026-12-20 · 审计对象：`webui/app.py`（3536 行，实测）
> 方法：AST 静态分析 + 源码逐段核对 + 数据文件实测
> 对应蓝图：《ModelHub v2.0 完整架构设计蓝图》Phase 0（代码审计）
> 结论先行：**当前是「单文件过程式脚本」，不是「模块化单体」。v2.0 的 Modular Monolith 目标需要按 Phase 0→2 渐进拆分，不能推倒重写。**

---

## 审计 1：app.py 源码结构

### 1.1 规模实测（AST 统计）

| 指标 | 数值 | 说明 |
|---|---|---|
| 总行数 | 3536 | 含内联 HTML/JS（约 L2039-3340，~1300 行） |
| 函数总数 | 118 | 顶层 103 + 嵌套 15 |
| 模块级变量 | 30 | 含 3 把锁、大量配置常量 |
| API 路由 | **47** | GET 18 / POST 29（**此前思维导图写 42 不准确**） |
| 线程启动点 | 8 处 | dl_watch / engine_check_worker / run_job 池 / sched |
| subprocess 调用 | 15 处 | 进程管理核心，分散在 10+ 个函数 |

### 1.2 全局可变状态（并发风险源）

30 个模块级变量中，**会被运行时修改**的有：

| 变量 | 行 | 风险 |
|---|---|---|
| `ENGINES` | L33 | 引擎更新/编辑时整体替换（`engine_upsert` 用 `global`） |
| `MODELS` | L34 | 下载注册/导入/删除时 append/替换 |
| `settings` | L126 | 多处 `settings.update()` + `save()`，**无锁保护** |
| `state` | L139 | 启停模型时改，有 `lock` 保护 |
| `DL_THREADS` | L818 | set，dl_add/retry 时改，有 `dl_lock` |
| `_HF_BASE_CACHE` | L674 | 镜像选择缓存，无锁 |

**锁只有 3 把**：`lock`(L300，保护 state)、`dl_lock`(L301，保护下载队列)、`_ENGINE_CHECK_LOCK`(L1090)。
`settings` / `MODELS` / `ENGINES` 的写操作**大多没有锁**——ThreadingHTTPServer 多线程下存在竞态（蓝图 §10.4 要解决的核心问题之一）。

### 1.3 进程管理逻辑（v2.0 Runtime Manager 的前身）

当前进程管理**完全内联在业务函数里**，没有独立的 Runtime 层：

- `start_model()` (L436)：查模型→资源判定→`lock`→端口占用检查（taskkill 外部进程）→`Popen`（带 `CREATE_BREAKAWAY_FROM_JOB` 让模型活过 WebUI 重启）→写 `state.json`
- `stop_locked()` (L427)：`taskkill /PID /T /F` 杀进程树→等端口释放
- `stop_model()` (L492)：区分「WebUI 启动的」vs「外部启动的」（跑 bat 起的）
- `ext_running()` (L532)：按 `/v1/models` 别名认回外部模型
- `port_pid()` (L520)：`netstat -ano` 解析端口→PID
- `_load_state()` (L89)：重启后核对 PID 命令行，防止 PID 复用误判

**关键设计点（v2.0 必须保留）**：
1. `CREATE_BREAKAWAY_FROM_JOB`——模型脱离计划任务 Job，WebUI 重启不误杀模型（L475）
2. PID 复用防护——`_load_state` 核对命令行而非只看 PID 在不在（L96-99）
3. 外部进程识别——端口被占时能认回并停掉用户手动跑的引擎

**与蓝图 §5 的差距**：没有 EngineAdapter 抽象、没有独立 Runtime 实体、没有端口分配器（写死 8080）、没有健康检查状态机。

### 1.4 线程清单

| 线程 | 启动点 | 职责 |
|---|---|---|
| `dl_watch` | L834 定义，main 启动 | 10s 巡检，restart_on_crash 自动拉起 |
| `engine_check_worker` | L1293 定义，main 启动 | 每日查引擎更新 |
| `run_job`（池） | L1014/L1215 等 | 下载/安装/转换/引擎更新任务 |
| `_run_sched_task` | L1915 区 | 定时任务 |
| 下载分段 worker | L1014 | 多线程分段下载 |

---

## 审计 2：API 依赖映射（47 路由 → 目标 Controller/Service）

### 2.1 现状：路由分发方式

`do_GET`(L3343) / `do_POST`(L3471) 用 **平铺 if-elif 链** 匹配 `u.path == "/api/xxx"`，直接调函数或内联拼 JSON。**没有 Controller 层、没有中间件、没有统一响应规范。**

### 2.2 完整映射表（按蓝图 §14 分类）

| 路由 | 方法 | 当前调用 | 目标 Controller | 目标 Service | 迁移难度 |
|---|---|---|---|---|---|
| `/api/models` | GET | inline | models | ModelService | 低 |
| `/api/engines` | GET | inline | engines | EngineService | 低 |
| `/api/hw` | GET | hw() | hardware | HardwareService | 低 |
| `/api/status` | GET | inline | runtimes | RuntimeService | 中（含 external 探测） |
| `/api/logs` | GET | inline | diagnostics | LogService | 低 |
| `/api/settings` | GET/POST | inline | settings | ConfigService | 中（validate 逻辑） |
| `/api/store` `/api/installed` | GET | inline | models | ModelService | 低 |
| `/api/recommend` | GET | inline | intelligence | ResourcePlanner | 中（placement 逻辑） |
| `/api/dl` `/api/dl/*` | GET/POST | dl_* | downloads | DownloadService | 中（队列状态机） |
| `/api/imgdl/*` | POST | img_* | capabilities | ComfyUIAdapter | 中 |
| `/api/start` `/api/stop` | POST | start_model/stop_model | runtimes | RuntimeService | **高**（进程管理核心） |
| `/api/chat` `/api/chatstream` | POST/GET | chat/chat_stream | ai | ChatService | 中（SSE 流式） |
| `/api/chats/*` | POST | chat_* | ai | ChatService | 低 |
| `/api/import` `/api/delmodel` `/api/openloc` | POST | import_gguf 等 | models | ModelService | 低 |
| `/api/hfsearch` | GET | hf_search | models | ModelProvider | 低 |
| `/api/schedules` | GET/POST | inline | jobs | JobService | 中 |
| `/api/probe` | GET | inline | runtimes | EngineService | 低 |
| `/api/modelproc` | GET | model_proc | runtimes | RuntimeService | 低 |
| `/api/agent` `/api/agent/run` | GET/POST | agent_* | ai | AgentService | 中 |
| `/api/skills` | GET/POST | skills_* | ai | SkillService | 低 |
| `/api/runsettings` | POST | inline | runtimes | RuntimeService | 低 |
| `/api/pushtest` | POST | push_send | platform | NotifyService | 低 |
| `/api/enginecheck` `/api/engineupdate` `/api/engines/edit` | POST | engine_* | engines | UpdateService | 低（12-20 新增，已较独立） |

### 2.3 迁移约束（蓝图 §14）

1. **保留全部旧路径**，新 Controller 委托到 Service，不改请求/响应结构
2. 先给每个路由建测试（回归基线），再拆
3. 兼容层：`/api/legacy/*` 过渡
4. 引擎更新系统（12-20 新增）已经相对独立，可作为**第一个试点**拆成 UpdateService

---

## 审计 3：引擎适配差异（五类引擎）

### 3.1 现状：没有 Adapter 抽象

当前引擎差异**散落在各处**，没有统一的 `EngineAdapter` 接口：

| 引擎 | 启动方式 | 健康检查 | 更新支持 | 进程管理 |
|---|---|---|---|---|
| **Basalt** | models.json 的 cmd（bat/python） | `http://127.0.0.1:8080/v1/models` | ✅ GitHub zip 覆盖 | 本地 taskkill |
| **Strata** | 同上 | 同上 | ✅ GitHub exe 安装器 | 本地 taskkill |
| **llama.cpp** | 同上（bat） | 同上 | ✅ GitHub zip（prerelease） | 本地 taskkill |
| **Magnitude** | ❌ 不启动（远程） | `http://10.144.144.5:10100/v1/models` | ❌ 只探测在线 | 无（远程） |
| **ComfyUI** | ❌ 不启动（外接） | `http://127.0.0.1:8188/system_stats` | ❌ 只探测 | 无（外接） |

### 3.2 关键差异点（Adapter 要封装的）

1. **local vs remote vs external**：`engines.json` 的 `kind` 字段已区分，但启动逻辑没充分利用——remote/external 根本不走 `start_model`
2. **健康检查 URL 各不相同**：`health` 字段存在 engines.json，但 `/api/engines`(L3372) 才用，启动流程没统一用
3. **更新能力差异**：只有 local 引擎能更新（`engine_update` L1219 检查 `kind != "local"` 拒绝远程）
4. **端口**：全部写死 `api_port`(8080)，ComfyUI 用 8188，Magnitude 用 10100——**没有端口分配器**

### 3.3 蓝图 §5.2 Adapter 接口对照

蓝图要求 `validate/build_command/start/stop/health_check/get_metrics/get_capabilities` 七方法。当前代码里：
- `build_command` ≈ start_model 里的 cmd 模板替换（L470-471，只处理 `{ctx}` 和 `8080`）
- `health_check` ≈ `http_ok(e["health"])`（L3372）
- 其余方法**不存在**

---

## 审计 4：数据迁移风险

### 4.1 数据文件全景（实测）

| 文件 | 位置 | 读写函数 | 当前状态 |
|---|---|---|---|
| engines.json | BASE | L33 读 / engine_* 写 | ✅ 正常，12-20 加了 github/version |
| models.json | BASE | L34 读 / 4 处写 | ✅ 正常，11 模型 |
| settings.json | BASE | L126 读 / 5 处写 | ✅ 正常，51 键 |
| state.json | BASE | _load_state / 启停写 | ✅ 正常 |
| schedules.json | BASE | L1943/1956 读写 | ✅ 正常 |
| chats.json | DATA | chats_load/save | ✅ 正常 |
| dl_state.json | DATA | dl_state/save | ✅ 正常 |
| agent.json | DATA | agent_load/save | ✅ 正常 |
| engine_check.json | DATA | engine_check_* | ✅ 正常（12-20 新增） |
| **skills.json** | BASE | **❌ 无代码读它** | ⚠️ **死文件**（14 字节，技能实际在 settings.skills） |

### 4.2 发现的真实问题

1. **skills.json 是死文件**：代码从不读它，技能存在 `settings.json` 的 `skills` 字段（L1680-1693）。迁移时应清理或合并，避免双源。
2. **BASE vs DATA 混用**：配置类（engines/models/settings/state/schedules）在 BASE，运行态（chats/dl_state/agent/engine_check）在 DATA。但 `MODELHUB_DATA` 可重定向 DATA，BASE 不可——**schedules 在 BASE 是历史遗留**，蓝图 §10 建议运行态统一进 SQLite。
3. **无原子写**：所有 `save()` 直接 `open(w)` 覆盖（L41），断电/并发可致损坏（蓝图 §10.4 要解决）。曾发生 models.json BOM 损坏事故（KB 记录 12-19）。
4. **load_json 静默吞异常**：解析失败回退默认值（L17-20），数据损坏无声扩散。

### 4.3 迁移兼容约束（蓝图 §19）

- 所有现有 JSON **必须保留**，先备份再迁移
- 不重命名模型目录、不移动权重
- settings.json 字段兼容（51 键都要认）
- 下载任务可恢复（dl_state 的分段文件路径不变）

---

## 审计 5：重构执行计划（逐文件逐函数）

### 5.0 总原则

**不推倒重写**（蓝图 §23）。app.py 保留为启动入口，逐步把函数搬到模块。每个 Phase 结束都能独立运行。

### 5.1 Phase 0 收尾：建立回归基线（前置）

在动任何代码前，先给 47 个路由建冒烟测试：

```
tests/
  test_smoke.py      # 起服务 → 逐个 GET/POST 47 路由 → 断言状态码和关键字段
  fixtures/          # engines/models/settings 的测试副本
```

**交付物**：`python -m pytest tests/test_smoke.py` 全绿 = 重构安全网就位。

### 5.2 Phase 1：安全与数据稳定（对应蓝图 Phase 1）

| 文件 | 改动 | 函数 |
|---|---|---|
| `webui/core/json_store.py` | 新建：原子写 + 文件锁 + Schema 校验 + 错误上报 | `atomic_save` / `safe_load` |
| `webui/app.py` | `load_json/load_data/save/save_data` 改为委托 json_store | L17-42 |
| `webui/app.py` | 绑定默认改 `127.0.0.1`，`api_lan=true` 才绑 0.0.0.0 + 强制 token | L3535 main |
| `webui/app.py` | `do_GET/do_POST` 入口加认证中间件 | L3343/L3471 |
| `webui/core/errors.py` | 新建：统一异常处理，load 失败写 error.log 而非静默 | — |

**验收**：断网/损坏 JSON 时服务不崩、error.log 有记录；局域网未授权请求被拒。

### 5.3 Phase 2：模块化拆分（对应蓝图 Phase 2）

按依赖方向从底层往上拆：

```
第一步：infrastructure/（无业务依赖，最先拆）
  json_store.py / filesystem.py / gpu.py（hw() L323）/ memory.py / network.py（port_open/port_pid）/ downloads.py（urlopen_dl）

第二步：domain/ + services/
  model_service.py（api_models L513 / import_gguf / remove_model）
  engine_service.py（http_ok L303 / engine_* 系列）
  hardware_service.py（hw L323 / placement L398）
  download_service.py（dl_* 系列 L1141-1189 / run_download）
  update_service.py（engine_check_* / engine_update —— 12-20 新增，最独立，首个试点）
  job_service.py（dl_add/retry/pause/cancel + run_job 分发）

第三步：runtime/（最难，最后拆）
  manager.py（start_model L436 / stop_model L492 / stop_locked L427）
  supervisor.py（dl_watch L834 / _load_state L89）
  ports.py（find_free_port L786 / port_pid L520）
  health.py（http_ok / api_models L513 / ext_running L532）
  adapters/base.py + basalt.py + strata.py + llama_cpp.py + magnitude.py + comfyui.py

第四步：api/（路由层）
  router.py（替代 do_GET/do_POST 的 if-elif 链）
  controllers/*.py（按审计 2 的映射表）
  middleware.py（认证/限流/CORS）

第五步：intelligence/
  placement.py（L398）/ resource_planner.py / model_router.py（新）
```

**app.py 最终只剩**：启动入口 + HTML 内联前端（或前端也抽到 frontend/）。

### 5.4 Phase 3+：Runtime Manager / Gateway（蓝图 Phase 3-4）

在 runtime/ 模块基础上：
- 引入 Engine/Model/Runtime 三实体（SQLite，蓝图 §10.2）
- EngineAdapter 七方法接口（蓝图 §5.2）
- 端口分配器（替代写死 8080）
- OpenAI 兼容 Gateway（`/v1/*`，蓝图 §6）

### 5.5 迁移清单汇总（函数级）

| 现函数 | 行 | 目标模块 | Phase |
|---|---|---|---|
| load_json/load_data/save/save_data | 17-42 | core/json_store | 1 |
| log_exc | 44 | diagnostics/logger | 1 |
| port_open/port_pid/find_free_port | 51/520/786 | infrastructure/network + runtime/ports | 1/3 |
| hw/placement | 323/398 | hardware_service + intelligence/placement | 2 |
| http_ok/api_models | 303/513 | engine_service / runtime/health | 2 |
| start_model/stop_model/stop_locked | 436/492/427 | runtime/manager | 3 |
| _load_state/ext_running/model_proc | 89/532/2017 | runtime/supervisor | 3 |
| dl_*（11 个函数） | 783-1189 | download_service + job_service | 2 |
| run_download/run_job/run_engine_* | 889-1340 | download_service / update_service | 2 |
| engine_check_*/engine_update/engine_upsert | 1155-1303 | update_service | 2（试点） |
| chat/chat_stream/chats_* | 552-1664 | ai/chat_service | 2 |
| agent_* / skills_* | 1680-1700 | ai/agent_service / skill_service | 2 |
| hf_search/hf_repo_files/resolve_hf_url | 741-887 | models/model_provider | 2 |
| import_gguf/remove_model | ~1380/1560 | models/model_service | 2 |
| do_GET/do_POST 路由链 | 3343-3530 | api/router + controllers | 2 |

### 5.6 风险与回滚

- 每个 Phase 独立 git tag（如 `v1-phase1`），出问题可回滚
- 拆分期间保持 47 路由全部可用（兼容层）
- 进程管理（Phase 3）最后动，且先在测试环境验证 BREAKAWAY_FROM_JOB 行为不变
- skills.json 死文件：Phase 1 时决定删除或合并进 settings，避免迁移时双源

---

## 附：审计中发现的、蓝图未覆盖的问题

1. **路由数实测 47 ≠ 蓝图假设的 42**——迁移清单以本报告 2.2 为准
2. **skills.json 死文件**——蓝图 §19.1 的保留清单没列它，需决定去留
3. **settings/MODELS/ENGINES 写操作无锁**——蓝图 §10 谈了 JSON 原子写，但没提内存态的并发保护；Phase 1 应一并处理
4. **引擎更新系统（12-20 新增）是现有代码里最接近「Service」形态的模块**，建议作为 Phase 2 第一个拆分试点验证流程