# ModelHub API 认证与授权矩阵（审计基线）

> 审计分支：`security/hotfix-p0`
> 审计提交：`6a9f15ff7afcc0b017fdec3312ae270a3ee78c7d`
> 审计日期：2026-12-22
> 范围：`webui/app.py` 中的 HTTP Handler
> 说明：本文件区分“当前已实现的认证”与“建议的操作授权等级”，不把建议策略误写成已实现能力。

## 1. 当前认证事实

- 服务固定绑定 `127.0.0.1`；当前代码不启用 LAN 监听。
- GET 对所有 `/api/*` 请求执行统一认证；POST 在读取请求体前执行统一认证。
- 认证检查 Host、Origin（存在时）、Sec-Fetch-Site（存在时）和每进程随机 API token。
- 页面根路由 `/` 注入 API token；同时设置 HttpOnly、SameSite=Strict cookie 供 EventSource 使用。
- API 请求体上限为 2 MiB。
- 当前所有 API 使用同一会话 token，没有按角色/操作划分的权限等级或逐操作再确认机制。
- `api_lan` 是设置/UI 字段，但服务端监听仍固定为 loopback；不能将该开关解释为已实现的远程访问能力。

**信任边界：** 当前方案定位为单机、单用户、本机回环访问。由于根页面可在 loopback 上读取并包含 token，同一台机器上以同一用户权限运行的其他本地进程不应被视为被该 token 隔离的安全主体。该 token 主要保护 API 不被无意或跨站调用，不是对抗本机同用户恶意进程的强身份认证。若要支持 LAN/多用户，应引入独立配对/身份认证、权限策略、CSRF 防护和审计后再开放监听。

## 2. 当前路由清单

审计发现 18 个 GET 方法路由和 29 个 POST 方法路由，共 47 个 method/path 入口、42 个不同路径。GET 与 POST 的通用认证门禁覆盖所有 `/api/*` GET 和所有 POST。

### GET — 只读/查询入口（18）

| 路由 | 建议授权等级 | 说明 |
|---|---|---|
| `/api/agent` | T1 | Agent 状态/信息读取 |
| `/api/chats` | T1 | 会话读取 |
| `/api/chatstream` | T1 | 流式读取；需验证 EventSource cookie |
| `/api/dl` | T1 | 下载任务状态；响应必须脱敏 |
| `/api/engines` | T1 | 引擎注册信息 |
| `/api/hfsearch` | T1 | 模型仓库搜索 |
| `/api/hw` | T1 | 硬件状态 |
| `/api/installed` | T1 | 已安装资源信息 |
| `/api/logs` | T2 | 日志可能包含本机路径/内部信息，建议受限读取与脱敏 |
| `/api/modelproc` | T1 | 模型进程状态 |
| `/api/models` | T1 | 模型列表 |
| `/api/probe` | T1 | 服务探测 |
| `/api/recommend` | T1 | 推荐/能力信息 |
| `/api/schedules` | T1 | 计划任务读取 |
| `/api/settings` | T2 | 设置读取；必须使用公开字段 allowlist，秘密只返回配置状态 |
| `/api/skills` | T1 | 技能读取；需审查内容是否包含敏感数据 |
| `/api/status` | T1 | 应用状态 |
| `/api/store` | T1 | 资源商店信息 |

### POST — 写入/操作入口（29）

| 路由 | 建议授权等级 | 主要风险/要求 |
|---|---|---|
| `/api/agent` | T3 | Agent 工具操作；文件写入必须限制工作区 |
| `/api/agent/run` | T3 | Agent 执行；客户端权限字段不可作为授权来源；命令执行默认禁用 |
| `/api/chat` | T2 | 发起推理/聊天；限制并发与资源 |
| `/api/chats` | T2 | 会话写入 |
| `/api/chats/append` | T2 | 会话追加 |
| `/api/chats/del` | T3 | 删除会话/消息；需确认和可恢复策略 |
| `/api/chats/edit` | T2 | 编辑会话 |
| `/api/chats/regen` | T2 | 重新生成，可能消耗推理资源 |
| `/api/delmodel` | T3 | 模型注册/文件删除；必须限制路径和防止误删 |
| `/api/dl/add` | T2 | 新建普通下载；公共 DTO 禁止创建内部安装任务 |
| `/api/dl/cancel` | T2 | 取消下载 |
| `/api/dl/clear` | T3 | 清理任务记录；避免误删活动任务状态 |
| `/api/dl/pause` | T2 | 暂停下载 |
| `/api/dl/proxy_test` | T2 | 网络请求；目标 URL/代理必须经过策略校验 |
| `/api/dl/retry` | T2 | 重试下载；不得重放内部 job |
| `/api/enginecheck` | T2 | 触发远程版本检查；受请求频率限制 |
| `/api/engines/edit` | T3 | 修改引擎注册表/路径 |
| `/api/engineupdate` | T3 | 安装/更新执行；只允许可信服务端创建任务 |
| `/api/imgdl` | T2 | 下载图像模型；目标与落盘路径校验 |
| `/api/imgdl/files` | T1/T2 | 查询远端模型文件清单；防 SSRF/滥用 |
| `/api/import` | T3 | 导入本地模型；路径必须限制并规范化 |
| `/api/openloc` | T3 | 打开本机目录；只能打开已登记资源或受控根目录 |
| `/api/pushtest` | T3 | 对外推送；可能触发外部副作用，目标 URL 需校验 |
| `/api/runsettings` | T3 | 修改运行/推理设置，影响资源与运行行为 |
| `/api/schedules` | T2/T3 | 计划任务写入；涉及自动执行时按 T3 保护 |
| `/api/settings` | T3 | 修改设置和秘密；响应脱敏，秘密更新需显式处理 |
| `/api/skills` | T2/T3 | 技能写入；若技能可触发工具应按 T3 审查 |
| `/api/start` | T3 | 启动模型/引擎，资源敏感 |
| `/api/stop` | T3 | 停止模型/引擎，必须避免影响外部进程 |

## 3. 建议的授权等级（尚未实现为独立角色系统）

- **T0 — 无认证：** 仅健康探针等明确不泄露信息的最小入口；当前不应向 LAN 暴露任何 T0 API。
- **T1 — 已认证只读：** 状态、模型/引擎列表、硬件信息等。
- **T2 — 已认证普通操作：** 聊天、会话编辑、普通下载、搜索等可逆操作。
- **T3 — 已认证敏感操作：** 删除、导入、启动/停止、引擎安装/更新、Agent 文件写入、设置秘密、计划执行、外部推送。应增加明确的用户确认、审计事件、参数约束和恢复方案。
- **T4 — 管理/远程能力：** LAN 配对、跨用户管理、命令执行、任意脚本或外部管理接口。默认关闭；启用前必须另行设计身份、授权、密钥轮换、CSRF、审计和安全测试。

当前实现只有统一会话 token，没有 T1–T4 的服务端授权判定。此表是下一阶段的目标策略，不是已完成实现声明。

## 4. 必须补齐的验证

1. 自动从 Handler AST 提取 GET/POST 路由，确保新增 `/api/*` 入口不能绕过统一认证。
2. 对每个 API 路由测试缺失 token、错误 token、错误 Host、跨站 Origin、恶意 Fetch Metadata 的拒绝行为。
3. 对 EventSource 测试 cookie 的 SameSite/HttpOnly 行为、过期/进程重启后的重新获取流程。
4. 对 T3 操作增加确认与审计设计，并测试确认缺失/重放/过期。
5. 对日志、设置、下载任务、Agent、错误响应进行敏感信息扫描。
6. 在隔离环境验证 Tauri/WebView 的真实 Host、Origin、cookie 和流式请求行为。
7. 任何 LAN 模式上线前，必须完成多用户威胁模型和独立认证方案；当前 loopback-only 默认不得被弱化。

## 5. 发布阻断项

- Tauri/WebView 的真实认证与 EventSource 集成尚未验收。
- T3 操作尚无统一的服务端分级授权/逐操作确认机制。
- 完整秘密字段与错误/日志输出审计尚未完成。
- 当前 token 机制不隔离同一机器、同一 OS 用户下的恶意本地进程。
- LAN 访问保持关闭；不允许仅通过 UI 设置打开监听。
