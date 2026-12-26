# ModelHub

本地模型中心：Tauri 真桌面壳 + Python 后端，统一管理 Basalt / Strata / llama.cpp 等本地推理引擎，含模型启停切换、下载管理（多线程 Range、镜像/代理）、模型目录、HF 搜索、GGUF 导入、对话/Agent、硬件监测。

当前版本：**v0.9.0-beta.2**（预发布）· 更新记录见 [CHANGELOG.md](CHANGELOG.md) · 下载见 [Releases](https://github.com/aiqinghaiwork361/Modelhub/releases)

## 界面

- `/`（及 `/console`）— 深蓝控制台工作台：真实 decode/prefill 速度、上下文用量、专家命中率、端口与模型状态（数据来自引擎日志，拿不到就留空）
- `/hub` — 暖白管理界面：模型/引擎管理、下载、设置

## 结构

- `modelhub-webui/` — Python 后端 + 内嵌前端（8901）
- `modelhub-ui/` — React 前端（桌面壳内嵌）
- `modelhub-tauri/` — Tauri 2 桌面壳（Rust），NSIS 安装包 + 签名自动更新
- `docs/` — 开发/发布手册（`docs/RELEASING.md` 为发布流程）
- `ModelHub项目分析-20261219.md` — 项目分析与问题清单

## 发布

版本号单一来源：`modelhub-tauri/src-tauri/tauri.conf.json` 的 `version`
（Cargo.toml、两个 package.json、前端 `APP_VERSION` 同步改）。
改版本号合入 `main`，或打 `v*` tag，即自动构建、签名并发布 GitHub Release，
tag 与版本号一致，带 `-beta.N` 自动标 prerelease。详见 `docs/RELEASING.md`。

## 更新记录

### v0.9.0-beta.2 — 2026-12-26

- 首个公开发布的预发布版：长期更新版同步合入 `main` 并打 tag 发布。
- 新增深蓝控制台工作台（`/` 与 `/console`，`/api/console` 真实指标），原界面移至 `/hub`。
- 自动发布链路：版本号合入 `main` 自动建 tag + Release + `latest.json` 自动更新。
- 含模型启停提速、下载管理与安全解压、鉴权/SQLite、显存预算自动 offload、桌面打包。

完整记录见 [CHANGELOG.md](CHANGELOG.md)。

## 说明

- 运行时状态（settings/state/dl_state/chats）、模型文件、密钥不入库，见 `.gitignore`。
- 图标二进制（icon.ico/png 等）由 `modelhub-tauri/scripts/make_icons.py` 在构建时生成。
