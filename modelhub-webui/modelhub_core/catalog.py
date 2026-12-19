HF_MODELS = [
    {"id":"qwen4-35b","name":"Qwen4-35B-A3B","repo":"unsloth/Qwen4-35B-A3B-GGUF","org":"阿里 Qwen","desc":"Qwen 最新一代 MoE（Qwen4 架构预览），每次只激活 6B，能看图；需要大内存","tags":["对话","看图","推理"],"released":"2026年8月发布","sizes":{"UD-Q2_K_XL":52.0,"UD-Q3_K_XL":68.0,"Q4_K_M":76.0},"rec":"UD-Q2_K_XL"},
    {"id":"qwen36-35b","name":"Qwen3.6 35B-A3B","repo":"unsloth/Qwen3.6-35B-A3B-GGUF","org":"阿里 Qwen","desc":"MoE 模型，每次只激活 3B，速度非常快，编程强，能看图","tags":["对话","编程","看图"],"released":"2026年4月发布","sizes":{"UD-Q2_K_XL":12.2,"UD-Q3_K_XL":15.5,"Q4_K_M":17.8},"rec":"UD-Q3_K_XL"},
    {"id":"qwen38-27b","name":"Qwen3.8 27B","repo":"unsloth/Qwen3.8-27B-GGUF","org":"阿里 Qwen","desc":"Qwen 最新稠密模型，综合能力强，能看图，24G 显存流畅","tags":["对话","看图"],"released":"2026年8月发布","sizes":{"UD-Q2_K_XL":9.4,"Q4_K_M":12.6,"Q5_K_M":14.8},"rec":"Q4_K_M"},
    {"id":"qwen36-27b","name":"Qwen3.6 27B","repo":"unsloth/Qwen3.6-27B-GGUF","org":"阿里 Qwen","desc":"稠密模型，长文写作和复杂推理，能看图","tags":["对话","看图"],"released":"2026年4月发布","sizes":{"UD-Q2_K_XL":9.4,"Q4_K_M":12.6},"rec":"Q4_K_M"},
    {"id":"qwen35-122b","name":"Qwen3.5 122B-A10B","repo":"unsloth/Qwen3.5-122B-A10B-GGUF","org":"阿里 Qwen","desc":"大号 MoE，64G 以上内存的电脑能跑，专家放内存","tags":["对话","看图"],"released":"2026年2月发布","sizes":{"UD-Q2_K_XL":42.6,"Q4_K_M":55.0},"rec":"UD-Q2_K_XL"},
    {"id":"qwen35-9b","name":"Qwen3.5 9B","repo":"unsloth/Qwen3.5-9B-GGUF","org":"阿里 Qwen","desc":"小巧全能，8G 显存流畅，能看图","tags":["对话","看图"],"released":"2026年3月发布","sizes":{"Q4_K_M":5.1,"Q5_K_M":6.0},"rec":"Q4_K_M"},
    {"id":"qwen35-4b","name":"Qwen3.5 4B","repo":"unsloth/Qwen3.5-4B-GGUF","org":"阿里 Qwen","desc":"低配电脑和纯 CPU 也能流畅对话","tags":["对话"],"released":"2026年3月发布","sizes":{"Q4_K_M":2.3,"Q5_K_M":2.8},"rec":"Q4_K_M"},
    {"id":"gemma4-31b","name":"Gemma 4 31B","repo":"unsloth/gemma-4-31b-it-GGUF","org":"Google","desc":"Gemma 4 最大号稠密模型，看图 + 长文","tags":["对话","看图"],"released":"2026年4月发布","sizes":{"UD-Q2_K_XL":10.8,"Q4_K_M":14.2},"rec":"UD-Q2_K_XL"},
    {"id":"gemma4-26b","name":"Gemma 4 26B-A4B","repo":"unsloth/gemma-4-26b-a4b-it-GGUF","org":"Google","desc":"Google 的 MoE 模型，每次激活 4B，看图和多语言都不错","tags":["对话","看图"],"released":"2026年4月发布","sizes":{"UD-Q2_K_XL":12.1,"UD-Q3_K_XL":15.0,"Q4_K_M":16.8},"rec":"UD-Q3_K_XL"},
    {"id":"gemma4-12b","name":"Gemma 4 12B","repo":"unsloth/gemma-4-12b-it-GGUF","org":"Google","desc":"中等大小，8–12G 显存的甜点，能看图","tags":["对话","看图"],"released":"2026年4月发布","sizes":{"Q4_K_M":6.8,"Q5_K_M":8.0},"rec":"Q4_K_M"},
    {"id":"gemma4-e4b","name":"Gemma 4 E4B","repo":"unsloth/gemma-4-e4b-it-GGUF","org":"Google","desc":"为笔记本和小显存设计，8G 显存或纯 CPU 也能跑，能看图","tags":["对话","看图"],"released":"2026年4月发布","sizes":{"Q4_K_M":5.0,"Q5_K_M":5.9},"rec":"Q4_K_M"},
    {"id":"gpt-oss-20b","name":"gpt-oss 20B","repo":"unsloth/gpt-oss-20b-GGUF","org":"OpenAI","desc":"OpenAI 开源 MoE，16G 显存就能流畅跑","tags":["对话","推理"],"released":"2025年8月发布","sizes":{"Q4_K_M":11.6,"Q5_K_M":13.4},"rec":"Q4_K_M"},
    {"id":"gpt-oss-120b","name":"gpt-oss 120B","repo":"unsloth/gpt-oss-120b-GGUF","org":"OpenAI","desc":"OpenAI 开源大号 MoE，专家放内存也能跑出不错速度","tags":["对话","推理"],"released":"2025年8月发布","sizes":{"Q4_K_M":62.8,"Q5_K_M":74.0},"rec":"Q4_K_M"},
    {"id":"glm-47-flash","name":"GLM-4.7 Flash","repo":"unsloth/GLM-4.7-Flash-GGUF","org":"智谱","desc":"智谱轻量 MoE，编程和智能体任务强","tags":["对话","编程"],"released":"2026年1月发布","sizes":{"UD-Q3_K_XL":14.0,"Q4_K_M":16.5},"rec":"UD-Q3_K_XL"},
    {"id":"devstral-24b","name":"Devstral Small 2 24B","repo":"unsloth/Devstral-Small-2-24B-GGUF","org":"Mistral","desc":"Mistral 的编程专用模型，写代码、改项目","tags":["对话","编程"],"released":"2025年12月发布","sizes":{"UD-Q3_K_XL":11.2,"Q4_K_M":13.5},"rec":"UD-Q3_K_XL"},
    {"id":"muse-glimmer-30b","name":"Muse Glimmer 30B","repo":"unsloth/Muse-Glimmer-30B-GGUF","org":"Meta","desc":"Meta 开源（Apache 2.0），擅长工具调用和本地智能体，能看图","tags":["对话","编程"],"released":"2026年8月发布","sizes":{"UD-Q3_K_XL":11.5,"Q4_K_M":14.0},"rec":"UD-Q3_K_XL"},
]

# 无审查模型目录（多厂商，2026-12-19 HF API 逐个核实仓库存在；GGUF 可直接下载登记，
# safetensors 原仓只登记地址、下载需先转 GGUF，界面明示不冒充可直接跑）
UNCENSORED_MODELS = [
    {"id":"sc117-qwen4-basalt","name":"Qwen4-35B-A3B SC117 abliterated (Basalt)","repo":"SC117/Qwen4-35B-A3B-abliterated-Basalt","org":"SC117 · 阿里 Qwen","desc":"本机最优：122–132 tok/s、24万上下文，已安装在用","tags":["无审查","对话"],"released":"已安装","sizes":{"NVFP4":32.0},"rec":"NVFP4","uncensored":True,"gguf":False},
    {"id":"sc117-qwen36-heretic","name":"Qwen3.6-35B-A3B uncensored heretic GGUF","repo":"SC117/Qwen3.6-35B-A3B-uncensored-heretic-Native-MTP-Preserved-APEX-GGUF","org":"SC117 · 阿里 Qwen","desc":"llama.cpp 通用版，63–64 tok/s，已安装","tags":["无审查","对话"],"released":"已安装","sizes":{"I-Compact":15.9},"rec":"I-Compact","uncensored":True,"gguf":True},
    {"id":"huihui-qwen3-32b-gguf","name":"Qwen3-32B abliterated GGUF","repo":"mradermacher/Qwen3-32B-abliterated-GGUF","org":"huihui-ai · 阿里 Qwen","desc":"稠密32B无审查，Q3档适合32G内存","tags":["无审查","对话","推理"],"released":"HF核实","sizes":{"Q3_K_M":15.0,"IQ4_XS":17.0,"Q2_K":12.0},"rec":"Q3_K_M","uncensored":True,"gguf":True},
    {"id":"huihui-r1-qwen32-gguf","name":"DeepSeek-R1-Distill-Qwen-32B abliterated GGUF","repo":"mradermacher/DeepSeek-R1-Distill-Qwen-32B-abliterated-GGUF","org":"huihui-ai · DeepSeek","desc":"R1蒸馏推理无审查版","tags":["无审查","推理"],"released":"HF核实","sizes":{"Q3_K_M":15.0,"IQ4_XS":17.0},"rec":"Q3_K_M","uncensored":True,"gguf":True},
    {"id":"mlabonne-gemma3-27b-gguf","name":"Gemma-3-27B-it abliterated GGUF","repo":"mradermacher/gemma-3-27b-it-abliterated-GGUF","org":"mlabonne · Google","desc":"Google Gemma3 无审查版，多语言","tags":["无审查","对话"],"released":"HF核实","sizes":{"Q3_K_M":12.5,"IQ4_XS":14.0},"rec":"Q3_K_M","uncensored":True,"gguf":True},
    {"id":"davidau-dark-champion","name":"Llama-3.2 Dark Champion 18.4B MoE uncensored GGUF","repo":"DavidAU/Llama-3.2-8X3B-MOE-Dark-Champion-Instruct-uncensored-abliterated-18.4B-GGUF","org":"DavidAU · Meta Llama","desc":"MoE合并无审查，速度快","tags":["无审查","对话"],"released":"HF核实","sizes":{"IQ4_XS":10.0,"Q3_k_m":8.5},"rec":"IQ4_XS","uncensored":True,"gguf":True},
    {"id":"huihui-qwen3-14b","name":"Qwen3-14B abliterated（原仓）","repo":"huihui-ai/Qwen3-14B-abliterated","org":"huihui-ai · 阿里 Qwen","desc":"safetensors原仓，需转GGUF","tags":["无审查","对话"],"released":"HF核实","sizes":{"BF16":28.0},"rec":"BF16","uncensored":True,"gguf":False},
    {"id":"huihui-qwen3-8b","name":"Qwen3-8B abliterated（原仓）","repo":"huihui-ai/Qwen3-8B-abliterated","org":"huihui-ai · 阿里 Qwen","desc":"小模型无审查，safetensors原仓","tags":["无审查","对话"],"released":"HF核实","sizes":{"BF16":16.0},"rec":"BF16","uncensored":True,"gguf":False},
    {"id":"huihui-llama33-70b","name":"Llama-3.3-70B-Instruct abliterated（原仓）","repo":"huihui-ai/Llama-3.3-70B-Instruct-abliterated","org":"huihui-ai · Meta","desc":"70B无审查原仓，本机跑不动仅收录","tags":["无审查","对话"],"released":"HF核实","sizes":{"BF16":140.0},"rec":"BF16","uncensored":True,"gguf":False},
    {"id":"thedrummer-cydonia","name":"Cydonia-24B-v4.1（原仓）","repo":"TheDrummer/Cydonia-24B-v4.1","org":"TheDrummer · Mistral","desc":"角色扮演向无审查合并模型","tags":["无审查","对话"],"released":"HF核实","sizes":{"BF16":48.0},"rec":"BF16","uncensored":True,"gguf":False},
    {"id":"sao10k-stheno","name":"L3-8B-Stheno-v3.2（原仓）","repo":"Sao10K/L3-8B-Stheno-v3.2","org":"Sao10K · Meta Llama","desc":"8B角色扮演无审查","tags":["无审查","对话"],"released":"HF核实","sizes":{"BF16":16.0},"rec":"BF16","uncensored":True,"gguf":False},
    {"id":"neversleep-lumimaid","name":"Lumimaid-v0.2-12B（原仓）","repo":"NeverSleep/Lumimaid-v0.2-12B","org":"NeverSleep · Mistral","desc":"12B角色扮演向","tags":["无审查","对话"],"released":"HF核实","sizes":{"BF16":24.0},"rec":"BF16","uncensored":True,"gguf":False},
]
IMG_MODELS = [
    {"id":"z-image-turbo","name":"Z-Image Turbo","repo":"Comfy-Org/Z-Image-Turbo","desc":"快速出图，8G 显存友好（有 NVFP4/int8 量化档）","kind":"画图"},
    {"id":"qwen-image","name":"Qwen-Image","repo":"Comfy-Org/Qwen-Image","desc":"中文文字渲染强","kind":"画图"},
    {"id":"sd-turbo","name":"Flux 文本编码器","repo":"comfyanonymous/flux_text_encoders","desc":"Flux 系模型配套编码器","kind":"画图"},
    {"id":"wan22-480p","name":"Wan2.2 14B","repo":"Comfy-Org/Wan-2.2","desc":"文生/图生视频；8G 显存选 int8_convrot 量化档，480P 起步","kind":"视频"},
    {"id":"ltx-video","name":"LTX-Video","repo":"Lightricks/LTX-Video","desc":"快速视频生成","kind":"视频"},
]

