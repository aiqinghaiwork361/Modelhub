# ModelHub 桌面版（Tauri 重构骨架）

按 LocModel 要点重构：**Tauri（Rust + 系统 WebView）桌面壳**，前端复用现有 Web UI
（`../modelhub-webui/app.py` 同一套界面与接口），**Web 版保留**，桌面版只是壳。
先不部署 9850；本机无 Rust 工具链，未编译 Windows 包，按下面步骤在 Windows 上构建。

## 架构

```
ModelHub.exe (Tauri/Rust)
  ├─ 单实例 + 托盘（关窗最小化到托盘，退出只关壳）
  ├─ ensure_backend: 8901 已有服务则复用；否则 pythonw 无黑窗拉起 app.py
  └─ WebView 打开 http://127.0.0.1:8901/（与 Web 版完全同一套 UI）
后端 app.py（stdlib 单文件）
  ├─ 引擎矩阵 engines.json / 模型注册表 models.json（外置，改配置不改代码）
  ├─ 分层规划 placement()：运行前按空闲显存/内存算放哪、判定、处置
  └─ 设置 settings.json：端口/路径/主题/告警阈值/预设档位，带校验
```

设计语言与 LocModel 同源 token：暖纸 `#f8f4ec`、陶土橙 `#bf5a36`、钢蓝 `#3e6288`、
18px 圆角、衬线大标题、人话文案、错误给解决办法。借鉴实现，不复制其代码/素材/商标。

## 引擎矩阵（已在注册表落地）

| 引擎 | 定位 | 匹配/接入 |
|---|---|---|
| Basalt | SC117/Shockem NVFP4，速度最快 | 本地 8080 |
| Strata | Compact/Balanced/Ultra 专家分层 | 本地 8080 |
| llama.cpp | GGUF 通用 | 本地 8080，`{ctx}` 占位吃设置上下文 |
| Magnitude | 模型远大于显存 | Mac mini 远程 10100 探测 |
| ComfyUI | 画图/视频外接 | 8188 探测，无则给安装引导 |

切换模型自动停旧模型、等 API 端口释放再启动（自动释放显存），记住上次模型；
速度只显实测值，不报预计。llama.cpp 按显卡自动匹配官方 build 是下一步
（注册表已留 path/health 字段，下载器未实现，不造假）。

## Windows 构建

前置：Rust（rustup，MSVC 工具链）、Node 18+、WebView2 Runtime（Win11 自带）、
Python 3（pythonw 在 PATH，后端运行时依赖）。

```powershell
cd D:\ModelHub\modelhub-tauri   # 或本工程实际路径
npm install
npm run sync                    # 同步 ../modelhub-webui 后端进 webui-bundle/
# 首次需生成图标（放一张 1024x1024 logo.png）:
npx tauri icon logo.png
npm run build                   # 产物: src-tauri\target\release\bundle\nsis\ModelHub_*.exe
```

开发调试：`npm run dev`（后端没起时壳会自动 pythonw 拉起；已起则复用）。

后端目录解析顺序：环境变量 `MODELHUB_WEBUI_DIR` → 安装包资源 `webui/` →
`D:\ModelHub\webui`。部署到 9850 时与现有计划任务 ModelHubWebUI 二选一或共存
（共存时壳复用 8901，不重复拉起）。

## 收费模式（仅记录，不实现）

LocModel：软件免费，会员卖高速下载（99/年、199/终身），卡下载痛点不卡功能。
ModelHub 自用阶段不实现收费；若产品化，收费点学它：卡真实痛点，不卡功能。
