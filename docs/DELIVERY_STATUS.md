# ModelHub 交付基线与当前状态

> 审查日期：2026-12-22
> 本文是仓库远端静态审查快照；不是本地 Windows/Tauri 实测报告。
> 当前工作基线：`security/hotfix-p0`（HEAD: `6a9f15ff7afcc0b017fdec3312ae270a3ee78c7d`）

## 1. 分支事实

| 分支 | 审查到的 HEAD / 状态 | 说明 |
|---|---|---|
| `main` | `e43fcc88bc05fefeb3de97effb4077b4fd742755` | 仓库默认分支 |
| `v1-upload` | `a75cf0ef55e555da025875a1e55a2c33c5e49ab1` | 安全修复分支的共同基线 |
| `security/hotfix-p0` | `6a9f15ff7afcc0b017fdec3312ae270a3ee78c7d` | 比 v1-upload 前进 67 个提交 |
| `refactor/architecture-foundation` | `99c4b3fa8a1e03b5233353f9f153b4725bcb6009` | 相对 main 仅新增重构计划文档 |
| `refactor/architecture-v1` | `66feb97af30cbfd739550501a8e41e1631d11ec8` | 包含模块化代码及测试，需独立审查 |
| `refactor/longterm-v2` | `8b7fd4f9e7c8e5bbc9af9a3c697671c1cc0a1b40` | 相对 main 前进 141 个提交，已有独立 UI/核心模块/测试/发布工作 |

重要：GitHub compare 返回 `v1-upload` 与 `refactor/longterm-v2` 没有共同祖先。两条实现线不能直接合并或按普通快进关系处理。不得在未完成 API、数据、运行时和测试对照前选定其一覆盖另一条。

## 2. security/hotfix-p0 已有成果

根据分支代码、`SECURITY-HOTFIX.md`、测试源码及 GitHub Actions Run #50：
- 默认 HTTP 监听地址为 `127.0.0.1`。
- API GET/POST 使用每进程 token；检查 Host、Origin、Fetch Metadata；EventSource 使用 HttpOnly/SameSite=Strict cookie。
- Agent 不信任客户端权限字段；命令执行暂时禁用。
- 公共下载 DTO 仅允许普通 HF 下载；内部安装/更新任务走可信内部入队路径。
- 未验证签名/哈希的 EXE 安装器被阻止执行。
- 设置响应对 HF/GitHub/第三方/推送凭据做脱敏；下载任务状态不暴露 URL 和凭据。
- ZIP 解压路径检查、符号链接/特殊文件拒绝、成员数和展开大小限制。
- 外发 HTTPS URL、DNS 公网地址、逐跳重定向、HTTPS 降级、HF/GitHub/代理/推送传输校验。
- GGUF 导入/删除/资源管理器路径边界保护。
- JSON 原子写、fsync、备份恢复、进程内文件锁和选定读改写序列化。

GitHub Actions Run #50（ID: 50603854963）已完成，Ubuntu 与 Windows、Python 3.12 两个 job 均成功。测试命令为源码级 unittest guardrails；它不等价于完整运行时或 Tauri/WebView 验收。

## 3. 仍未达到正式发布条件

### P0 / 权限与认证
- 逐项审查 47 个 API 路由的授权矩阵，明确只读、普通写入、破坏性操作、Agent/下载/引擎管理等权限。
- LAN 监听当前固定为 loopback；`api_lan` UI 设置不能被视为已经实现 LAN 安全访问。任何 LAN 模式必须先有身份认证、配对/授权、CSRF/来源校验、权限分级和审计。
- Agent 命令执行目前禁用；若恢复，必须有服务端授权、受限 argv/可执行文件白名单、工作目录约束、超时、输出限制和审计。

### 运行时验收
- 真实 Windows 下载、HF 镜像、GitHub Release、代理、断点续传、取消/重试。
- Windows junction/symlink 与路径删除边界。
- JSON 写入中断、备份恢复、并发写入；多进程共享数据目录行为。
- 实际模型安装/卸载、引擎启停、异常退出与状态恢复。
- Tauri/WebView 登录态、API token 注入、EventSource 聊天流、应用关闭/重启与升级。
- 真实目标环境构建、干净安装、升级和回滚。

### 工程与产品验收
- 更新安全文档中的过期勾选框和阶段状态，避免“代码已实现”与“验收已通过”混淆。
- 形成 API 清单、核心用户旅程和可复现端到端测试。
- 对跨进程锁、代理信任边界、秘密存储和错误可观测性作出明确产品决策。

## 4. 下一步执行顺序

1. 盘点全部 API 路由，建立认证/授权矩阵和未授权请求测试。
2. 审查 Tauri 与 WebView 的本地认证/流式请求兼容性，补集成测试。
3. 建立 Windows 运行时验收清单与隔离测试夹具，不操作生产模型和推理服务。
4. 并行只读审查 `refactor/architecture-v1` 与 `refactor/longterm-v2`，比较 API、数据格式、Runtime 生命周期、UI、测试和发布能力。
5. 形成有证据的分支整合 ADR；未获批准前不合并、不切换正式基线。
6. P0 运行时验收通过后，再进入模块化重构与正式发布工程。

## 5. 生产保护

开发和 CI 不连接生产机器，不启动/停止 8080 推理服务，不触碰 3425 Magpie，不下载/删除真实模型，不覆盖用户设置、聊天、任务和模型目录。所有破坏性测试使用临时目录和隔离进程。
