# ModelHub

本地模型中心：Tauri 真桌面壳 + Python 单文件后端（`modelhub-webui/app.py`，前端内嵌），统一管理 Basalt / Strata / llama.cpp 等本地推理引擎，含模型启停切换、下载管理（多线程 Range、镜像/代理）、无审查模型目录、HF 搜索、GGUF 导入、对话/Agent、硬件监测。

## 结构

- `modelhub-webui/` — Python 后端 + 内嵌前端（8901）
- `modelhub-tauri/` — Tauri 2 桌面壳（Rust）
- `ModelHub项目分析-20261219.md` — 项目分析与问题清单

## 说明

- 运行时状态（settings/state/dl_state/chats）、模型文件、密钥不入库，见 `.gitignore`。
- 图标二进制（icon.ico/png 等）因推送通道限制未入库，源包在本地 zip 中保留，可由 `modelhub-tauri/logo.png` 重新生成。
