# 更新记录

## 未发布

- 同步 9850 现行控制台 UI 定版（深色 `hub.html`，根路径跳转 `/hub`），替换旧暖白界面与深蓝工作台页。

## v0.9.0-beta.2 — 2026-12-26

首个公开发布的预发布版：本地长期更新版（longterm-v2）同步合入 `main` 并打 tag 发布。

### 新增

- **深蓝控制台工作台**：WebUI 根路径 `/`（及 `/console`）改为 Basalt 风格深蓝仪表盘，
  原暖白界面移至 `/hub`。新增 `GET /api/console`，从 Basalt 运行日志解析真实指标——
  实时/最近一次完成的 decode 与 prefill 速度、上下文用量/ceiling/配置值、
  专家命中率、模型 loaded 状态、网关与 ComfyUI 端口状态；拿不到的数据显示为空，不编造。
- **自动发布链路**：版本号文件合入 `main`（或打 `v*` tag）即触发 release workflow，
  自动跑后端测试、构建 Windows NSIS 安装包、签名 updater 产物，并创建
  tag `vX.Y.Z` 与 GitHub Release（含 `latest.json`，应用内自动更新可用）。
  带 `-beta.N` 的版本自动标为 prerelease。

### 既有能力（longterm-v2 同步入 main）

- Tauri 2 真桌面壳 + Python 后端，统一管理 Basalt / Strata / llama.cpp 等本地推理引擎。
- 模型启停/切换轮询提速、状态刷新优化；下载管理（多线程 Range、镜像/代理、
  暂停/续传、安全解压防 ZIP 路径穿越）。
- 鉴权 + SQLite 状态存储、暖白设置界面、模型路径设置闭环。
- 通用默认配置 + 显存预算自动 offload。
- 桌面打包与 GitHub Releases 自动更新（签名校验、passive 安装保留数据）。

### 说明

- 这是 beta 预发布版，Windows 安装包与应用内更新全链仍在实测中。
- 运行时状态、模型文件、密钥不入库，见 `.gitignore`。

## v0.9.0-beta.1 — 未发布

内部版本号，曾用于 CI 构建验证，未打 tag、未发 Release。
