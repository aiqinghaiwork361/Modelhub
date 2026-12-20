# LocModel 要点 → ModelHub 落地对照（2026-12-18 更新）

本机 ModelHub（webui/app.py，v3）已完全复刻 LocModel v3.8 的 UI 与功能，
后端为标准库单文件（psutil 可选），前端 10 导航页 + 设置页 7 个分类，设计 token 同源。

| LocModel 要点 | ModelHub 状态 |
|---|---|
| 桌面壳（Tauri/WebView） | ✅ `modelhub-tauri/` 骨架复用 8901 后端；本机无 Rust 未编译 |
| 引擎矩阵 | ✅ engines.json 五引擎（Basalt/Strata/llama.cpp/Magnitude/ComfyUI），路径可外置改 |
| 模型商店 + 一键下载 | ✅ 内置 16 个推荐模型（unsloth 量化档），`/api/store` 选档下载，完成后自动登记 models.json |
| 搜索 HuggingFace | ✅ 关键词 / 仓库 / 粘贴链接；本机自动走 hf-mirror.com（官方常被墙），令牌可选 |
| 画图 / 视频模型 | ✅ ComfyUI 权重真实读仓库文件列表（Z-Image / Qwen-Image / Wan2.2 / LTX），下到 ComfyUI models 目录 |
| 导入本地 GGUF | ✅ 选文件即识别量化/层数/专家数/显存，登记进 models.json |
| 已安装模型管理 | ✅ 扫描 model 目录未登记 GGUF，运行/删除/打开位置 |
| 运行页 | ✅ 启动/停止/切换、参数滑杆（上下文/温度/输出上限）+ 预设、日志尾巴；**外部 bat 启动的模型也能识别并停止** |
| 分层规划（放哪/速度/首载） | ✅ placement() 按真实 vram/ram 算；启动前拦截 + 「仍然启动」强制；错误指出真凶（top 内存占用） |
| 对话（多会话/流式/工具条） | ✅ 本地多会话持久化 chats.json；SSE 流式 token 逐段；编辑/删/重新生成/导出 |
| Agent | ✅ 任务 CRUD + 用当前模型执行 + 工作文件夹 + 技能注入 |
| 定时任务 | ✅ schedules.json 增删 + 推送渠道（Telegram/飞书/钉钉/ntfy/微信/QQ） |
| 监测 | ✅ GPU/显存/内存/CPU/温度/D盘 实时 + 曲线 + 告警阈值；模型进程资源 |
| 设置 7 分类 | ✅ 常规/模型与显卡/推理引擎/会员与下载/第三方API/高级/关于；校验越界给解决办法 |
| 切换自动释放显存 | ✅ stop_locked 停旧等端口；模型 BREAKAWAY_FROM_JOB 活过 WebUI 重启 |
| 错误给解决办法 | ✅ 全部 API 带 hint；被吞异常落 error.log（pythonw 无控制台可查） |

## 本机实测（9850X3D · 5060 Ti 8G · 32G）

- SC117 NVFP4 首载约 1–2 分钟；显存 5.5G + 内存 ~15G（专家分层）。
- 桌面常驻开销占 7G+ 显存时 placement 会判「显存不够」，属如实反映；force 可强启（Basalt 弹性 KV）。
- 3425 Hermes 网关（strata-poly）常驻 ~13G 内存，勿与模型抢占。

## 遗留（非 LocModel 功能，属本机环境）

- ComfyUI 未安装：画图/视频页探测 8188 为空，权重可先下到数据目录 comfyui-models/。
- llama.cpp 按显卡自动匹配官方 build 仍未做（注册表留了字段）。
