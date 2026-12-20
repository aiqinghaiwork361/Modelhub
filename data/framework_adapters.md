# ModelHub 多框架适配说明

## 已接入（本机可用）

| 框架 | 类型 | 状态 | 启动命令形态 |
|---|---|---|---|
| llama.cpp | 进程型 | ✅ 已装 | `llama-server.exe -m {model} --port {port}` |
| Strata | 进程型 | ✅ 已装 | `strata-poly.exe --model {model} ...` |
| Basalt | 进程型 | ✅ 已装 | `basalt.exe serve --config {config} --python ...` |
| Ollama | 服务型 | ⏳ 安装中 | `ollama serve` 常驻 + 模型按名字 |
| KoboldCpp | 进程型 | ⏳ 下载中 | `koboldcpp.exe --model {model} --port {port}` |

## 待接入（Linux / WSL2 专属，8G 卡收益低）

vLLM、SGLang、ExLlamaV2、LMDeploy、TensorRT-LLM ——
已在 `framework_adapters.json` 预留启动模板，换 Linux/WSL2 环境或加显存后可直接启用。

## 两类框架的关键差异

### 进程型（llama/strata/basalt/koboldcpp/vllm/sglang）
- 每个模型一个进程，端口独立
- 判活：`GET /health`（字段：llama 用 `status`，basalt/strata 用 `loaded`）
- 日志：stdout 解析速度（各框架格式不同，见 parse_log 正则）
- ModelHub 现有逻辑直接复用

### 服务型（ollama / LM Studio）
- 一个常驻服务托管所有模型，模型是**名字**不是文件路径
- 判活：`GET /api/tags`（服务在不在）+ 模型是否已 load
- 模型清单：从 `/api/tags` 拉，不走 files 扫描
- 参数（num_ctx 等）在请求时传，不是启动 flag
- **需要新写一类适配器，不能复用进程型逻辑**

## ModelHub 数据驱动接入的已知边界

反汇编摸清的硬编码点（改 exe 前无法消除）：

1. `discover_models` 只扫 `*.gguf / *.strata` → 其他格式需硬链接伪装
2. `engine_kind` 只认 `llama / lite / poly` → 其他引擎需伪装 `llama`
3. `start` 分支：仅 `llama` 走 `exe+args`，其余强制 strata server.py → 进程型框架统一伪装 llama
4. 参数面板/flag 映射/日志解析均三分支硬编码 → 参数面板对伪装框架不准确（但不影响运行）

## 服务型框架（ollama）接入方案

不依赖 ModelHub exe 改动，独立脚本方案：

1. `ollama serve` 常驻（开机自启或 ModelHub 启动时拉起）
2. 模型清单从 `GET http://127.0.0.1:11434/api/tags` 拉取
3. 加载模型 = `POST /api/generate`（首次请求自动加载，之后常驻显存）
4. 测速 = `POST /v1/chat/completions`（ollama 的 OpenAI 兼容端点）
5. 卸载模型 = `POST /api/generate` 带 `keep_alive: 0`

## 模型下载加速（已配置思路）

- Ollama 模型：`OLLAMA_MODEL_SERVER=https://mirror.ollama.com`
- HF 模型：`hf-mirror.com`（多线程分段下载，实测 85MB/s）
- ModelScope：`cdn-lfs-cn-1.modelscope.cn`（国内 CDN，10-14MB/s 单线程）
