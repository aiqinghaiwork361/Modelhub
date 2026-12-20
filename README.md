# ModelHub 索引

更新：2026-12-17（依据《9850X3D 无审查模型峰值测试报告-20261217》整理）
机器：Ryzen 7 9850X3D + RTX 5060 Ti 8G + 32G DDR5
原则：只保留无审查模型；官方/非无审查已删；未证实保留待确认。模型文件不挪位（配置与 bat 引用现路径），本文件做索引。

## 无审查模型（保留）

| 模型 | 位置 | 引擎 | 大小 | 峰值速度 | 上下文 | 启动配置 |
|---|---|---|---|---|---|---|
| Qwen4-35B-A3B-abliterated-NVFP4（SC117）★首选 | AI-Models\models\basalt-sc117\ | Basalt 0.7.3 | 32.02GiB | 122-132 tok/s(32K)；111-121(512K+q4kv) | 真实上限 24 万 | basalt\basalt-v0.7.3-windows-x64\config-sc117-512k-q4kv.json（长）/ config-sc117-fast.json（极速） |
| Qwen4-35B-A3B-Abliterated-NVFP4（Shockem） | AI-Models\models\basalt-shockem\ | Basalt | 32.02GiB | 88-112 tok/s(32K) | 131K 实测 | config-shockem-fast.json / config-shockem-long.json |
| Qwen4-35B-A3B-Compact-abliterated | model\ | Strata | 10.70GiB | 64-67 tok/s | 262K 名义 | strata.py launch --model-path D:\ModelHub\model\Qwen4-35B-A3B-Compact-abliterated.strata --context 256k --kv int8 --vision off --ple q4 --effort off --port 8080 |
| Qwen4-35B-A3B-Balanced-abliterated | model\ | Strata | 21.08GiB | 41-43 tok/s | 262K 名义 | 同上换文件名；空闲内存仅 0.1GB，不推荐日常 |
| Qwen4-35B-A3B-Ultra-abliterated | model\ | Strata | 26.15GiB | 8.5-8.7 tok/s | 262K 名义 | 专家走 SSD，不推荐 |
| Qwen3.6-35B-A3B-uncensored-heretic GGUF | model\ | llama.cpp | 15.85GiB | 63-64 tok/s | 131K | llama\Qwen3.6-35B-A3B-mtp.bat（-ngl 99 --n-cpu-moe 30 kv q8_0） |

必需组件（勿删）：model\Qwen4-35B-A3B-PLE-Q4.gguf、Vision.strata、MTP.strata、Loop.safetensors、model\main\ 准备缓存 19.5GiB、model\tokenizer\。

关键调优：Basalt ple-io 必须 direct（ram 会把专家挤到 SSD，速度减半）；KV 拉大上下文用 q4_0 档。

## 未证实（保留待确认，勿删勿当无审查用）

| 模型 | 位置 | 大小 | 状态 |
|---|---|---|---|
| Qwen3.8-Flash-Next-Gyro-S-TQ1_0 | model\ + Strata-Models\packs\gyro-gyro-s\ | 54.47+24.02GiB | 无无审查证据也无官方实锤；已装好启动成功未测速，等确认再处置 |

## 已删除（2026-12-17）

官方/非无审查共 151.50GiB：STQ 2.5bpw（证实官方直量化）、官方 NVFP4 包、UD-IQ4_XS/UD-Q4_K_XL 分片、trunk40、PLE-Q8_0、Qwen2.5-7B、StrataTest 残缺副本、mmproj 等。
整理轮再删 3.10GiB：失效 STQ/官方配置、官方残留目录与标记、已解压的安装包 zip/tar.gz、测试日志。

## 引擎与目录

- basalt\basalt-v0.7.3-windows-x64\ Basalt 引擎+调优配置（config-sc117-* / config-shockem-* / config-tune-*）
- llama\ llama.cpp + Strata q4-lite + 启动 bat；llama_release\ LlamaLocal
- AI-Models\Strata-main\ Strata 源码；PolyStrata\、ollama\（无模型）、mini\mini-dev\ ModelHub 程序
- data\ ModelHub 数据；scripts\ 工具脚本（勿外传）；window-profile\ 浏览器配置
- 3425 端口为 magpie 网关（Hermes 后端 yueyu/qwen36-uncensored-poly），与本地模型文件无关，勿停。

## Hermes 接入建议

SC117 + config-sc117-512k-q4kv.json；context_length 240000，compression.threshold_tokens 90000，工具输出限流 6000 字节/200 行。
