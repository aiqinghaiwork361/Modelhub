# ADR-0001：ModelHub 分支整合与交付基线

- 状态：Proposed（待 PR/CI 与目标环境验收）
- 日期：2026-12-22
- 决策范围：项目代码主线、架构候选与安全修复的整合方式

## 背景

仓库存在两条彼此独立的历史线：

1. `main` → `refactor/architecture-v1` → `refactor/longterm-v2`。其中 `longterm-v2` 相对 `architecture-v1` 前进 9 个提交，并具备 React、FastAPI、SQLite、Tauri 2 和 Windows NSIS CI。
2. `v1-upload` → `security/hotfix-p0`。安全分支相对 `v1-upload` 前进 67 个提交。

GitHub compare 确认：`security/hotfix-p0` 与 `main`、`refactor/longterm-v2` 没有共同祖先，不能直接 merge/cherry-pick 作为普通分支整合。

## 决策

1. 将 `refactor/longterm-v2` 作为新版架构的**候选目标线**，不是立即替换正式默认分支。
2. 将 `security/hotfix-p0` 作为安全实现与回归测试的**参考线**。
3. 安全能力通过逐项审查、适配、测试的方式移植到 `longterm-v2`；不尝试合并无共同祖先的历史。
4. 所有移植工作在 `refactor/*` 独立分支完成，以 PR 回到 `refactor/longterm-v2`。
5. `main` 继续保持默认分支；在功能覆盖、数据迁移、Windows 安装/升级、运行时和安全验收全部通过前，不切换默认分支、不发布新版。
6. 不把 CI 绿灯等同于生产验收；目标 Windows 环境验证仍是发布阻断门槛。

## 证据

- `refactor/longterm-v2` 的 GitHub Actions Run #249：Python 测试、前端构建、Windows NSIS 构建和打包 Python runtime smoke test 均成功。
- `security/hotfix-p0` 的 Run #50：Ubuntu/Windows 源码 guardrail 测试成功。
- `refactor/fde-security-parity` 正在将下载 SSRF 防护、公共任务 DTO、健康探测限制和敏感状态脱敏移植到新版架构；本 ADR 创建时 Windows CI 仍待完成。

## 不变量

- 不操作生产机器的模型进程、8080 推理 API 或 3425 Magpie 网关。
- 不移动、覆盖、删除用户模型权重和运行数据。
- 不将密钥、Token、模型权重或运行态数据提交到 Git。
- 不在安全验收未完成时开启 LAN 监听或恢复任意命令执行。

## 后续验收

- 完成新版 SSRF、路径、任务队列、日志/设置脱敏与 Agent 权限审计。
- 完成 SQLite 迁移、备份恢复和旧数据兼容验证。
- 完成 Tauri/WebView 的认证、EventSource、关闭/重启和升级测试。
- 完成真实 Windows 干净安装、升级、回滚和用户旅程验收。
- 与旧版功能清单逐项对照，确认无关键功能回退。
