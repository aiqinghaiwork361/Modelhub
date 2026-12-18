#!/usr/bin/env python3
# ModelHub Web UI v3 - LocModel 全功能移植（设计语言同 LocModel v3.8），stdlib 为主，psutil 可选，pythonw 无黑窗运行。
import json, os, re, socket, subprocess, threading, time, urllib.request, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("MODELHUB_PORT", "8901"))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # pythonw 无控制台，子进程不带此标志会闪黑窗
DATA = os.environ.get("MODELHUB_DATA", BASE)            # 数据目录（对话/下载队列/技能/Agent 等）
CONFIG = os.environ.get("MODELHUB_CONFIG", BASE)          # 用户配置目录（设置/状态/计划）

try:
    import psutil  # 可选：模型进程资源监控、CPU 占用
except Exception:
    psutil = None

def load_json(name, default):
    # Mutable manifests/config belong in the per-user data directory. The install
    # directory is a read-only migration fallback, never the write destination.
    config_names = ("settings.json", "state.json", "schedules.json", "models.json", "engines.json")
    roots = [CONFIG, BASE] if name in config_names else [BASE]
    for root in dict.fromkeys(roots):
        try:
            with open(os.path.join(root, name), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            continue
        except Exception:
            return default
    return default

def load_data(name, default):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f: return json.load(f)
    except Exception: return default

def save_data(name, obj):
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, name), "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False)
    except Exception: pass

ENGINES = load_json("engines.json", {"engines": []})["engines"]
MODELS = load_json("models.json", {"models": []})["models"]
STATE_FILE = os.path.join(CONFIG, "state.json")
SETTINGS_FILE = os.path.join(CONFIG, "settings.json")
SCHED_FILE = os.path.join(CONFIG, "schedules.json")

def save(name, obj):
    try:
        root = CONFIG if name in ("settings.json", "state.json", "schedules.json", "models.json", "engines.json") else BASE
        os.makedirs(root, exist_ok=True)
        tmp = os.path.join(root, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, os.path.join(root, name))
    except Exception as e:
        log_exc(f"save {name}", e)

def log_exc(where, e):
    """pythonw 没有控制台：被吞掉的异常写进 error.log，否则线上出了问题无从查起。"""
    try:
        with open(os.path.join(DATA, "error.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{where}] {type(e).__name__}: {e}\n")
    except Exception: pass

def port_open(p, host="127.0.0.1"):
    s = socket.socket(); s.settimeout(0.6)
    try: return s.connect_ex((host, p)) == 0
    finally: s.close()

def img_model_files(repo):
    """列 ComfyUI 模型仓库里真正的权重文件（safetensors / gguf / pt / ckpt），不读 README。"""
    base = hf_base()
    token = settings.get("hf_token") or None
    try:
        info = hf_repo_files(repo, token)
        files = [f for f in info.get("files", []) if f.lower().endswith((".safetensors", ".gguf", ".pt", ".ckpt", ".bin", ".pth"))]
        return {"ok": True, "repo": repo, "files": files}
    except Exception as e:
        return {"ok": False, "error": f"读取仓库文件列表失败：{e}",
                "hint": "检查网络；需要同意协议的仓库请在 设置→高级 填 HuggingFace 令牌。"}

# ComfyUI 各类模型对应的子目录（官方目录约定）
COMFY_SUBDIR = {"画图": "checkpoints", "视频": "models/diffusion_models", "default": "models"}

def img_download(repo, file, kind):
    """下 ComfyUI 模型权重到 ComfyUI 的 models 对应子目录；ComfyUI 没装时下到数据目录 comfyui-models/ 待手动放入。"""
    m = next((x for x in IMG_MODELS if x["repo"] == repo), None)
    kind = kind or (m or {}).get("kind") or "default"
    sub = COMFY_SUBDIR.get(kind, COMFY_SUBDIR["default"])
    comfy_root = (settings.get("engine_paths") or {}).get("comfyui") or ""
    dest_dir = os.path.join(comfy_root, "models", sub) if comfy_root and os.path.isdir(comfy_root) else os.path.join(DATA, "comfyui-models", sub)
    os.makedirs(dest_dir, exist_ok=True)
    base = hf_base()
    url = f"{base}/{repo}/resolve/main/{urllib.parse.quote(file)}"
    dest = os.path.join(dest_dir, os.path.basename(file))
    job = {"kind": "download", "name": f"{(m or {}).get('name', repo)} · {os.path.basename(file)}",
           "url": url, "dest": dest, "repo": repo, "file": file, "register": False,
           "token": settings.get("hf_token") or None}
    r = dl_add(job)
    r["dest"] = dest; r["comfy_installed"] = bool(comfy_root and os.path.isdir(comfy_root))
    return r

def _load_state():
    """重启 WebUI 后认回还在跑的模型。模型已脱离 Job 独立存活，所以不能只看 PID 在不在——
    PID 会被系统复用，必须核对命令行里确实是该模型的启动命令。"""
    s = load_json("state.json", {})
    if s.get("pid"):
        try:
            m = next((x for x in MODELS if x["id"] == s.get("running")), None)
            key = (os.path.basename(m["cmd"][0]).lower() if m and m.get("cmd") else "")
            if psutil is not None:
                cmdline = " ".join(psutil.Process(int(s["pid"])).cmdline()).lower()
                alive = (not key) or key in cmdline or (m and os.path.basename(m["file"]).lower() in cmdline)
            else:
                r = subprocess.run(["tasklist", "/FI", f"PID eq {s['pid']}"], capture_output=True, text=True, creationflags=NO_WINDOW)
                alive = str(s["pid"]) in r.stdout
            if alive and port_open(settings.get("api_port", 8080)): return s
        except Exception: pass
        s.update(running=None, pid=None, since=None); save("state.json", s)
    return {"running": None, "pid": None, "since": None, "last": s.get("last")}
DEFAULT_SETTINGS = {
    "ctx": 131072, "temperature": 0.7, "max_tokens": 1024, "preset": "long",
    "api_port": 8080, "gateway_port": 3425, "model_dir": r"D:\ModelHub\model",
    "engine_paths": {e["id"]: e.get("path", "") for e in ENGINES},
    "autostart": True, "theme": "light", "font_scale": 1.0,
    "system_prompt": "你是一个乐于助人的本地 AI 助手，回答简洁准确。",
    "alerts": {"vram_pct": 92, "ram_free_gib": 2.0, "temp_c": 85, "gpu_util_pct": 98},
    # ---- LocModel 移植新增 ----
    "art_dir": "", "work_dir": "", "data_dir": DATA,
    "thinking": "默认", "nommap": "auto", "restart_on_crash": False,
    "flash_attn": True, "spec_decode": True, "api_lan": False,
    "cpu_engine": False, "accel": "", "accel_model": "",
    "chat_scroll": "bottom", "lang": "auto", "close_action": "exit",
    "minimize_tray": False, "hf_mirror": "", "hf_token": "", "github_prefix": "",
    "hf_endpoint": "https://huggingface.co",
    "downloads": {"server": "auto", "servers": [], "mirror": "hf-mirror", "proxy": "", "proxies": [], "threads": 8},
    "run": {}, "model_settings": {},
    "third_party": [], "skills": [], "agent": {"tasks": []}, "push": {},
}
settings = {**DEFAULT_SETTINGS, **load_json("settings.json", {})}
settings["alerts"] = {**DEFAULT_SETTINGS["alerts"], **(settings.get("alerts") or {})}
settings["engine_paths"] = {**DEFAULT_SETTINGS["engine_paths"], **(settings.get("engine_paths") or {})}
for k, v in DEFAULT_SETTINGS.items():
    if k not in ("alerts", "engine_paths", "downloads") and not isinstance(v, dict):
        settings.setdefault(k, v)
settings.setdefault("downloads", {})
settings.setdefault("run", {})
settings.setdefault("model_settings", {})
settings.setdefault("third_party", [])
settings.setdefault("skills", [])
settings.setdefault("agent", {"tasks": []})
settings.setdefault("push", {})
state = _load_state()  # 依赖 settings（API 端口）和 MODELS（核对命令行），必须放在二者之后
PRESETS = {
    "fast":    {"label": "快",   "ctx": 32768,  "temperature": 0.7, "max_tokens": 1024},
    "long":    {"label": "长",   "ctx": 131072, "temperature": 0.7, "max_tokens": 2048},
    "extreme": {"label": "极限", "ctx": 240000, "temperature": 0.6, "max_tokens": 4096},
}
def validate_settings(body):
    """返回 (clean, error_dict)。越界直接拒绝并给人话解决办法，不静默钳制。"""
    clean = {}
    def num(key, lo, hi, cast=float, label=""):
        if key not in body: return True
        try: v = cast(body[key])
        except Exception:
            clean["_err"] = err(f"{label or key} 不是数字", f"填 {lo}–{hi} 之间的数字。"); return False
        if not (lo <= v <= hi):
            clean["_err"] = err(f"{label or key} 超出范围：{v}", f"允许 {lo}–{hi}。改回范围内再保存。"); return False
        clean[key] = v; return True
    for args in [("ctx",8192,262144,int,"上下文长度"),("temperature",0,2,float,"温度"),
                 ("max_tokens",64,16384,int,"单次输出上限"),("api_port",1024,65535,int,"模型 API 端口"),
                 ("gateway_port",1024,65535,int,"Hermes 网关端口"),("font_scale",0.85,1.3,float,"字体缩放")]:
        if not num(*args): return clean, clean.pop("_err")
    if clean.get("api_port") and clean.get("gateway_port") and clean["api_port"] == clean["gateway_port"]:
        return {}, err("两个端口不能相同", "模型 API 与 Hermes 网关要用不同端口，比如 8080 和 3425。")
    if clean.get("api_port") == PORT:
        return {}, err("模型 API 端口不能和 ModelHub 本身相同", f"ModelHub 占着 {PORT}，换一个，比如 8080。")
    if "preset" in body:
        if body["preset"] not in PRESETS and body["preset"] != "custom":
            return {}, err("未知预设档位", "选 快 / 长 / 极限，或自定义。")
        clean["preset"] = body["preset"]
        if body["preset"] in PRESETS:
            for k in ("ctx","temperature","max_tokens"): clean.setdefault(k, PRESETS[body["preset"]][k])
    if "theme" in body:
        if body["theme"] not in ("light","dark","auto"):
            return {}, err("未知主题", "选 浅色 / 深色 / 跟随系统。")
        clean["theme"] = body["theme"]
    if "autostart" in body: clean["autostart"] = bool(body["autostart"])
    if "model_dir" in body: clean["model_dir"] = str(body["model_dir"])[:300]
    if "system_prompt" in body: clean["system_prompt"] = str(body["system_prompt"])[:4000]
    if "engine_paths" in body and isinstance(body["engine_paths"], dict):
        clean["engine_paths"] = {**settings["engine_paths"],
            **{k: str(v)[:300] for k, v in body["engine_paths"].items() if k in settings["engine_paths"]}}
    if "alerts" in body and isinstance(body["alerts"], dict):
        a = dict(settings["alerts"])
        for k, lo, hi in [("vram_pct",50,100),("ram_free_gib",0.5,16),("temp_c",60,100),("gpu_util_pct",50,100)]:
            if k in body["alerts"]:
                try: v = float(body["alerts"][k])
                except Exception: return {}, err(f"告警阈值 {k} 不是数字", f"填 {lo}–{hi} 之间的数字。")
                if not (lo <= v <= hi): return {}, err(f"告警阈值 {k} 超出范围：{v}", f"允许 {lo}–{hi}。")
                a[k] = v
        clean["alerts"] = a
    # ---- LocModel 移植新增字段 ----
    for k in ("art_dir","work_dir","hf_mirror","hf_token","github_prefix","hf_endpoint","accel_model"):
        if k in body: clean[k] = str(body[k])[:300]
    for k in ("thinking","chat_scroll","lang","close_action","nommap","accel"):
        if k in body: clean[k] = str(body[k])[:40]
    for k in ("restart_on_crash","api_lan","cpu_engine","minimize_tray"):
        if k in body: clean[k] = bool(body[k])
    if "third_party" in body and isinstance(body["third_party"], list):
        tp = []
        for item in body["third_party"][:10]:
            if isinstance(item, dict) and item.get("name"):
                tp.append({"id": str(item.get("id") or f"tp{len(tp)}")[:30], "name": str(item["name"])[:60],
                           "base_url": str(item.get("base_url",""))[:200], "key": str(item.get("key",""))[:200],
                           "model": str(item.get("model",""))[:120]})
        clean["third_party"] = tp
    if "downloads" in body and isinstance(body["downloads"], dict):
        d = dict(settings["downloads"])
        if "server" in body["downloads"]: d["server"] = str(body["downloads"]["server"])[:20]
        if "servers" in body["downloads"] and isinstance(body["downloads"]["servers"], list):
            d["servers"] = [str(s)[:200] for s in body["downloads"]["servers"][:8]]
        if body["downloads"].get("mirror") in ("hf-mirror", "official", "auto"):
            d["mirror"] = body["downloads"]["mirror"]
        if "proxy" in body["downloads"]: d["proxy"] = str(body["downloads"]["proxy"])[:200].strip()
        if isinstance(body["downloads"].get("proxies"), list):
            d["proxies"] = [str(x)[:200].strip() for x in body["downloads"]["proxies"][:8] if str(x).strip()]
        if "threads" in body["downloads"]:
            try: d["threads"] = max(1, min(16, int(body["downloads"]["threads"])))
            except Exception: pass
        clean["downloads"] = d
    if "push" in body and isinstance(body["push"], dict):
        p = dict(settings["push"])
        for k in ("telegram_token","telegram_chat","ntfy_topic","feishu_webhook","dingtalk_webhook","wechat_url","qq_url"):
            if k in body["push"]: p[k] = str(body["push"][k])[:300]
        clean["push"] = p
    # 任一核心参数被手动改动且未指定预设 -> 标记自定义
    if "preset" not in clean and any(k in clean for k in ("ctx","temperature","max_tokens")):
        match = next((k for k,v in PRESETS.items()
                      if all(clean.get(f, settings.get(f)) == v[f] for f in ("ctx","temperature","max_tokens"))), None)
        clean["preset"] = match or "custom"
    return clean, None
def apply_autostart(enabled):
    """Windows 计划任务开关；非 Windows / 任务不存在时如实返回说明，不假装成功。"""
    try:
        r = subprocess.run(["schtasks","/Change","/TN","ModelHubWebUI",
                            "/ENABLE" if enabled else "/DISABLE"],
                           capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
        if r.returncode == 0: return "已" + ("开启" if enabled else "关闭") + "登录自启"
        return "计划任务 ModelHubWebUI 不存在或无权限，自启状态未改变（部署时由 deploy.ps1 创建）"
    except Exception as e:
        return f"当前系统不支持计划任务开关（{type(e).__name__}），自启状态未改变"
lock = threading.Lock()
dl_lock = threading.Lock()

def http_ok(url, timeout=2):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r: return r.status == 200
    except Exception: return False

_CPU_NAME = None
def cpu_name():
    """CPU 型号：注册表 ProcessorNameString 最可靠；拿不到再退回 platform。只查一次并缓存。"""
    global _CPU_NAME
    if _CPU_NAME: return _CPU_NAME
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            _CPU_NAME = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except Exception:
        import platform
        _CPU_NAME = platform.processor() or platform.machine()
    return _CPU_NAME

def hw():
    out = {"gpu": None, "vram_used": None, "vram_total": None, "gpu_util": None, "temp": None,
           "ram_total": None, "ram_free": None, "d_free": None, "cpu_pct": None,
           "cpu_name": None, "power": None, "power_max": None, "ram_used": None}
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw,power.limit",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8, creationflags=NO_WINDOW)
        parts = [x.strip() for x in r.stdout.strip().split(",")]
        out.update(gpu=parts[0], vram_used=int(parts[1]), vram_total=int(parts[2]),
                   gpu_util=int(parts[3]), temp=float(parts[4]))
        try: out["power"] = float(parts[5])
        except Exception: pass
        try: out["power_max"] = float(parts[6])
        except Exception: pass
    except Exception: pass  # 无 N 卡 / 驱动未就绪：显存字段保持 None，前端按「未检测到」显示
    try:
        import ctypes
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        ms = MS(); ms.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
        out["ram_total"] = round(ms.ullTotalPhys / 2**30, 1)
        out["ram_free"] = round(ms.ullAvailPhys / 2**30, 1)
        out["ram_used"] = round(out["ram_total"] - out["ram_free"], 1)
    except Exception as e:
        log_exc("hw.ram", e)  # 内存读不到会让分层判定退化成 32G 默认值，必须留痕
    try:
        import shutil; out["d_free"] = round(shutil.disk_usage("D:\\").free / 2**30, 1)
    except Exception as e:
        log_exc("hw.disk", e)
    if psutil is not None:
        try:
            out["cpu_pct"] = psutil.cpu_percent(interval=None)
        except Exception as e:
            log_exc("hw.cpu", e)
    out["cpu_name"] = cpu_name()
    return out

def live_running():
    """state.running 可能是陈旧的（模型被 OOM 杀掉时 WebUI 收不到通知）。
    以「进程活着 + API 端口通」为准，并在发现不符时顺手把 state 纠正回来。"""
    mid = state.get("running")
    if not mid: return None
    pid = state.get("pid")
    alive = False
    if psutil is not None and pid:
        try: alive = psutil.pid_exists(int(pid))
        except Exception: alive = False
    elif pid:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, creationflags=NO_WINDOW)
        alive = str(pid) in r.stdout
    if not alive:
        # 进程已经不在了：纠正 state，别让「切换启动」被一个幽灵进程挡住
        state.update(running=None, pid=None, since=None); save("state.json", state)
        return None
    return mid

def top_ram_hogs(n=3, min_gib=1.0):
    """列出占内存最多的几个进程，让「内存吃紧」的提示能指出真凶而不只是让用户关浏览器。"""
    if psutil is None: return []
    out = []
    try:
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                rss = p.info["memory_info"].rss / 2**30
                if rss >= min_gib: out.append((p.info["name"] or "?", round(rss, 1)))
            except Exception: pass
    except Exception: pass
    out.sort(key=lambda x: -x[1])
    return out[:n]

def placement(m, h):
    """启动前分层判定：按 8G 显存 / 32G 内存算放哪、能不能跑。"""
    vram_total = (h["vram_total"] / 1024) if h.get("vram_total") else 8
    vram_free = vram_total - (h["vram_used"] / 1024 if h.get("vram_used") else 0)
    ram_free = h.get("ram_free") if h.get("ram_free") is not None else 32
    need_v, need_r = m.get("vram_gib", 6), m.get("ram_gib", 16)
    cur = live_running()           # 真实在跑的模型（已核实进程存活）
    running_self = cur == m["id"]
    if running_self: verdict, hint = "正在运行", "已经在跑了，直接去对话页用。"
    elif not m.get("cmd"): verdict, hint = "不可启动", "这个模型定性未证实，先确认再启用。"
    # 切换启动会先停掉当前模型并释放它的显存/内存，所以有模型在跑时只看它自己释放后的余量：
    # 这里简单按「当前有模型在跑 → 资源检查放宽」处理，与启动时 stop_locked() 的行为一致
    elif vram_free < need_v - 1 and not cur:
        verdict, hint = "显存不够", f"空闲显存约 {vram_free:.1f}G，需要约 {need_v}G。先关游戏或占显存的程序再启动。"
    elif ram_free < need_r - 4 and not cur:
        hogs = top_ram_hogs()
        hog_txt = "、".join(f"{n}({g}G)" for n, g in hogs)
        verdict = "内存吃紧"
        hint = (f"空闲内存约 {ram_free:.1f}G，需要约 {need_r}G。"
                + (f"现在占内存最多的是 {hog_txt}。" if hog_txt else "")
                + "先关掉不用的程序，或选 Compact、Qwen3.6 这类轻的。")
    else:
        verdict, hint = "可以跑", f"显卡放约 {need_v}G、内存放约 {need_r}G，首载{m.get('first_load','约 1 分钟')}。"
    return {"vram_gib": need_v, "ram_gib": need_r,
            "disk_gib": max(0, round(m.get("size_gib", 0) - need_v - need_r, 1)),
            "verdict": verdict, "hint": hint}

def err(msg, hint): return {"ok": False, "error": msg, "hint": hint}

def stop_locked():
    pid = state["pid"]
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
    state.update(running=None, pid=None, since=None); save("state.json", state)
    for _ in range(30):
        if not port_open(settings.get("api_port",8080)): break
        time.sleep(0.5)

def start_model(mid, switch=False, force=False):
    m = next((x for x in MODELS if x["id"] == mid), None)
    if not m: return err("没找到这个模型", "刷新页面再试；模型清单在 models.json。")
    if not m.get("cmd"): return err("该模型不可一键启动", "定性未证实，确认后再在 models.json 里补启动命令。")
    if not os.path.exists(m["file"]): return err("模型文件缺失", f"检查 {m['file']} 是否还在，盘符或目录可能变了。")
    # 启动前先判内存/显存：这台机器上 SC117 加载要 ~15G 常驻，不够时加载 30 秒后才会 OOM 退出。
    # 默认拦下并说明是谁占的；force=True 时放行（Basalt 有弹性 KV，显存紧时能挤进去，由用户决定）。
    if not live_running() and not force:
        h = hw(); pl = placement(m, h)
        if pl["verdict"] in ("内存吃紧", "显存不够"):
            return {**err(f"现在启动很可能失败：{pl['verdict']}", pl["hint"]),
                    "verdict": pl["verdict"], "force_hint": "确认要试的话，点「仍然启动」。"}
    with lock:
        if state["running"] == mid: return {"ok": True, "pid": state["pid"], "already": True}
        if state["running"]:
            if not switch:
                return err(f"已有模型在跑：{state['running']}",
                           "点「切换启动」会自动停掉它、释放显存再启动新模型。注意 Hermes 后端会短暂中断。")
            stop_locked()
        api_port = settings.get("api_port", 8080)
        if port_open(api_port):
            # 端口被占：可能是外部启动的模型（跑 bat 起的）。切换启动时先把它停掉再启动。
            if switch:
                pid = port_pid(api_port)
                if pid:
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                                   capture_output=True, creationflags=NO_WINDOW)
                    for _ in range(30):
                        if not port_open(api_port): break
                        time.sleep(0.5)
                if port_open(api_port):
                    return err(f"{api_port} 仍被占用", "外部程序占着模型接口，没停下来。去任务管理器结束它，或在设置页换 API 端口。")
            else:
                return err(f"{api_port} 已被占用", "有别的程序占了模型接口。先在运行页看日志，或关掉占用该端口的程序再启动；也可以在设置页换 API 端口。")
        cmd = [str(settings.get("ctx", 131072)) if c == "{ctx}" else
               (str(api_port) if c == "8080" else c) for c in m["cmd"]]
        log = open(os.path.join(BASE, f"run-{mid}.log"), "ab")
        # 模型要活过 WebUI：用 BREAKAWAY_FROM_JOB 脱离计划任务的 Job 对象，
        # 否则 Stop-ScheduledTask 重启 WebUI 时会把正在跑的模型一起杀掉。
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
        try:
            p = subprocess.Popen(cmd, cwd=m.get("cwd"), stdout=log, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError:
            # Job 不允许 breakaway（未设置 JOB_OBJECT_LIMIT_BREAKAWAY_OK）时退回普通启动，至少能跑
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                p = subprocess.Popen(cmd, cwd=m.get("cwd"), stdout=log, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, creationflags=flags)
            except Exception as e:
                return err(f"启动失败：{e}", "多半是引擎路径变了。去设置页核对引擎路径，或看运行页日志。")
        except Exception as e:
            return err(f"启动失败：{e}", "多半是引擎路径变了。去设置页核对引擎路径，或看运行页日志。")
        state.update(running=mid, pid=p.pid, since=time.time(), last=mid); save("state.json", state)
    return {"ok": True, "pid": p.pid}

def stop_model():
    with lock:
        if not state["pid"] and not state["running"]:
            # WebUI 没拉过模型，但端口上可能有外部启动的（跑 bat 起的 basalt）：认得就按它停
            ext = ext_running()
            pid = port_pid(settings.get("api_port", 8080))
            if not pid:
                return err("没有运行中的模型", "不用停，直接选模型启动即可。")
            r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, text=True, creationflags=NO_WINDOW)
            ok = r.returncode == 0
            state.update(running=None, pid=None, since=None, last=ext["id"] if ext else state.get("last"))
            save("state.json", state)
            for _ in range(30):
                if not port_open(settings.get("api_port", 8080)): break
                time.sleep(0.5)
            name = (next((m["name"] for m in MODELS if m["id"] == ext["id"]), None) or ext["model"]) if ext else ext["model"]
            return {"ok": ok, "external": True, "name": name}
        stop_locked()
    return {"ok": True}

def api_models():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{settings.get('api_port',8080)}/v1/models", timeout=4) as r:
            d = json.load(r)
        return [x.get("id") for x in d.get("data", []) if x.get("id")]
    except Exception: return []

def port_pid(port):
    """监听指定端口的进程 PID（netstat -ano 解析；取不到返回 None）。"""
    try:
        r = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=8, creationflags=NO_WINDOW)
        for line in r.stdout.splitlines():
            p = line.split()
            if len(p) >= 5 and p[3] == "LISTENING" and p[1].endswith(f":{port}"):
                try: return int(p[4])
                except ValueError: pass
    except Exception: pass
    return None

def ext_running():
    """API 端口上有模型在跑、但不是 WebUI 启动的（比如用户直接跑了 bat）。
    按 /v1/models 的别名/文件名认回 models.json 里的条目，让运行页能显示并停掉它。
    认不出的原样返回 model 名，前端显示「外部启动」。"""
    if not port_open(settings.get("api_port", 8080)): return None
    names = [n.lower() for n in api_models() if n]
    target = names[0] if names else None
    if not names:
        # 端口开着但模型清单还没返回（加载中）：按「外部、认不出」处理
        return {"id": None, "model": None, "external": True}
    for m in MODELS:
        al = (m.get("alias") or "").lower()
        if al and al in names:
            return {"id": m["id"], "model": target, "external": True}
    for m in MODELS:
        stem = os.path.basename(m.get("file", "")).lower().split(".")[0]
        if len(stem) > 6 and (stem in target or target in stem):
            return {"id": m["id"], "model": target, "external": True}
    return {"id": None, "model": target, "external": True}

def chat(messages):
    api_port = settings.get("api_port", 8080)
    if not port_open(api_port):
        return err("模型还没就绪", f"先在模型页启动一个模型，等 {api_port} 就绪（首载约 1–4 分钟）再发消息。")
    if settings.get("system_prompt") and not any(m.get("role") == "system" for m in messages):
        messages = [{"role": "system", "content": settings["system_prompt"]}] + messages
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{api_port}/v1/models", timeout=5) as r:
            model = json.load(r)["data"][0]["id"]
        body = json.dumps({"model": model, "messages": messages,
                           "temperature": settings.get("temperature", 0.7),
                           "max_tokens": settings.get("max_tokens", 1024)}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{api_port}/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=300) as r: d = json.load(r)
        return {"ok": True, "model": model, "reply": d["choices"][0]["message"]["content"],
                "usage": d.get("usage"), "seconds": round(time.time() - t0, 1)}
    except Exception as e:
        return err(f"对话失败：{e}", f"模型可能还在加载或刚崩了。去运行页看日志尾巴，确认 {api_port} 在线再重试。")

def chat_stream(messages, on_chunk):
    """SSE 流式对话：把 token 逐段推给 on_chunk(data_dict)。"""
    api_port = settings.get("api_port", 8080)
    if not port_open(api_port):
        return err("模型还没就绪", f"先在模型页启动一个模型，等 {api_port} 就绪（首载约 1–4 分钟）再发消息。")
    if settings.get("system_prompt") and not any(m.get("role") == "system" for m in messages):
        messages = [{"role": "system", "content": settings["system_prompt"]}] + messages
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{api_port}/v1/models", timeout=5) as r:
            model = json.load(r)["data"][0]["id"]
        body = json.dumps({"model": model, "messages": messages,
                           "temperature": settings.get("temperature", 0.7),
                           "max_tokens": settings.get("max_tokens", 1024),
                           "stream": True}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{api_port}/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        t0 = time.time()
        full, usage, tok = [], None, 0
        with urllib.request.urlopen(req, timeout=300) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"): continue
                data = line[5:].strip()
                if data == "[DONE]": break
                try: chunk = json.loads(data)
                except Exception: continue
                try:
                    delta = chunk["choices"][0].get("delta", {})
                    piece = delta.get("content") or ""
                    if piece:
                        full.append(piece); tok += max(1, len(piece) // 2)
                        on_chunk({"type": "token", "text": piece})
                except Exception: pass
                if chunk.get("usage"): usage = chunk["usage"]
        secs = round(time.time() - t0, 1)
        on_chunk({"type": "done", "model": model, "reply": "".join(full),
                  "seconds": secs, "usage": usage or {},
                  "tok_s": round(tok / secs, 1) if secs > 0 and tok else None})
        return {"ok": True}
    except Exception as e:
        on_chunk({"type": "error", "error": str(e),
                  "hint": f"模型可能还在加载或刚崩了。去运行页看日志尾巴，确认 {api_port} 在线再重试。"})
        return {"ok": False, "error": str(e)}

def log_tail(mid, n=60):
    path = os.path.join(BASE, f"run-{mid}.log") if mid else None
    if not path or not os.path.exists(path): return ""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 65536))
            lines = f.read().decode("utf-8", "replace").splitlines()
        return "\n".join(lines[-n:])
    except Exception: return ""

# ================= LocModel 移植：模型商店 / 下载 / 对话 / 技能 / Agent =================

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

_HF_BASE_CACHE = {"base": None, "t": 0.0}

def _reachable(host_url, timeout=3):
    """用裸 socket 建连接判可达。urlopen 的 timeout 对慢连接不生效（建连本身能拖 10s+），
    socket.create_connection 的 timeout 才是硬上限。"""
    try:
        host = urllib.parse.urlparse(host_url).hostname or host_url
        s = socket.create_connection((host, 443 if host_url.startswith("https") else 80), timeout=timeout)
        s.close(); return True
    except Exception:
        return False

def hf_base():
    """选一个现在能通的 HF 端点，进程内缓存 10 分钟。
    用户手动设了 hf_mirror 就听用户的；否则先试国内镜像（本机官方 huggingface.co
    实测常被墙/建连超时，hf-mirror.com 稳定可达），镜像不通再回官方。"""
    user = (settings.get("hf_mirror") or "").strip()
    if user: return user.rstrip("/")
    sel = (settings.get("downloads") or {}).get("mirror", "hf-mirror")
    if sel == "official": return "https://huggingface.co"
    if sel == "hf-mirror": return "https://hf-mirror.com"
    now = time.time()
    if _HF_BASE_CACHE["base"] and now - _HF_BASE_CACHE["t"] < 600:
        return _HF_BASE_CACHE["base"]
    for cand in ("https://hf-mirror.com", settings.get("hf_endpoint") or "https://huggingface.co"):
        if _reachable(cand):
            _HF_BASE_CACHE.update(base=cand.rstrip("/"), t=now)
            return cand.rstrip("/")
    _HF_BASE_CACHE.update(base="https://hf-mirror.com", t=now)
    return "https://hf-mirror.com"   # 都探不通时仍返回镜像，让调用方拿到能行动的地址


def dl_proxy():
    return ((settings.get("downloads") or {}).get("proxy") or "").strip()

def urlopen_dl(req, timeout=30):
    """下载专用 opener：settings.downloads.proxy 非空时走该 HTTP 代理（如 N100 mihomo 127.0.0.1:7890）。"""
    proxy = dl_proxy()
    if proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)

def dl_job_status(jid):
    try:
        for j in dl_state()["jobs"]:
            if j["id"] == jid: return j.get("status")
    except Exception: pass
    return None

def dl_proxy_test(body):
    proxy = str(body.get("proxy") or dl_proxy()).strip()
    mirror = body.get("mirror") or (settings.get("downloads") or {}).get("mirror", "hf-mirror")
    base = "https://huggingface.co" if mirror == "official" else "https://hf-mirror.com"
    t0 = time.time()
    try:
        req = urllib.request.Request(base + "/api/models?limit=1", headers={"User-Agent": "ModelHub/3.0"})
        if proxy:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
            r = opener.open(req, timeout=12)
        else:
            r = urllib.request.urlopen(req, timeout=12)
        r.read(64); r.close()
        return {"ok": True, "ms": round((time.time() - t0) * 1000), "base": base, "proxy": proxy or "直连"}
    except Exception as e:
        return {"ok": False, "error": f"测试失败：{e}", "hint": "检查代理地址（如 http://127.0.0.1:7890）是否在线，或换镜像源。", "base": base}

def hf_repo_files(repo, token=None, mirror=None):
    base = (mirror or hf_base()).rstrip("/")
    url = f"{base}/api/models/{repo}"
    if token: url += f"?token={urllib.parse.quote(token)}"
    req = urllib.request.Request(url, headers={"User-Agent": "ModelHub/3.0"})
    with urllib.request.urlopen(req, timeout=12) as r: d = json.load(r)
    siblings = d.get("siblings") or []
    files = []
    for s in siblings:
        fn = s.get("rfilename", "")
        if fn.lower().endswith((".gguf", ".safetensors", ".json", ".txt", ".bin")):
            files.append(fn)
    return {"repo_id": d.get("id", repo), "gated": bool(d.get("gated")),
            "downloads": d.get("downloads", 0), "likes": d.get("likes", 0),
            "last_modified": d.get("lastModified", ""), "files": files[:200]}

def hf_search(q):
    q = (q or "").strip()
    if not q: return {"results": [], "hint": "输入模型名或仓库名搜索。"}
    if "/" in q or q.lower().startswith(("unsloth/", "bartowski/", "ggml-org/", "lmstudio-community/", "comfy-org/", "meta-llama/", "google/")):
        repo = q if "/" in q else q.split()[0]
        try:
            info = hf_repo_files(repo)
            return {"results": [{"repo_id": info["repo_id"], "gated": info["gated"],
                                 "downloads": info["downloads"], "files": len(info["files"]),
                                 "file_list": info["files"]}]}
        except Exception as e:
            return {"results": [], "error": f"查询失败：{e}", "hint": "确认仓库名，或在 设置→高级 里填 HuggingFace 镜像再试。"}
    # 关键词搜索
    base = hf_base()
    url = f"{base}/api/models?search={urllib.parse.quote(q)}&limit=20&sort=downloads"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "ModelHub/3.0"})
        with urllib.request.urlopen(req, timeout=15) as r: d = json.load(r)
        out = []
        for m in d if isinstance(d, list) else []:
            out.append({"repo_id": m.get("id",""), "downloads": m.get("downloads",0),
                        "likes": m.get("likes",0), "last_modified": m.get("lastModified","")})
        return {"results": out}
    except Exception as e:
        return {"results": [], "error": f"搜索失败：{e}", "hint": "检查网络，或在 设置→高级 里填 HuggingFace 镜像。"}

def dl_state(): return load_data("dl_state.json", {"jobs": []})
def save_dl_state(d): save_data("dl_state.json", d)

def find_free_port(base, tries=10):
    p = base
    for _ in range(tries):
        if not port_open(p): return p
        p += 1
    return base

def run_job(job):
    """后台线程执行一个下载/安装/转换任务；状态写 dl_state.json，崩溃可重启续传。"""
    jid = job["id"]
    DL_THREADS.add(jid)
    try:
        if job["kind"] == "download":
            run_download(job)
        elif job["kind"] == "engine":
            run_engine_install(job)
        elif job["kind"] == "comfyui":
            run_comfyui_install(job)
        elif job["kind"] == "convert":
            run_convert(job)
    except Exception as e:
        with dl_lock:
            d = dl_state()
            for j in d["jobs"]:
                if j["id"] == jid: j.update(status="error", error=str(e)[:300], finished=time.time())
            save_dl_state(d)
        log_exc(f"dl job {jid} failed", e)
    finally:
        DL_THREADS.discard(jid)

DL_THREADS = set()   # 正在跑的下载任务 id；dl_rescan 用它区分「真在跑」与「重启后残留」

def dl_rescan():
    """启动时核对队列：running 但线程已不在的下载任务自动续传（分段文件保留），
    其他任务标 error。重启 WebUI 不丢下载进度。"""
    resume = []
    with dl_lock:
        d = dl_state(); changed = False
        for j in d["jobs"]:
            if j.get("status") == "running" and j["id"] not in DL_THREADS:
                if j.get("kind") == "download":
                    resume.append(dict(j)); DL_THREADS.add(j["id"])
                else:
                    j.update(status="error", error="WebUI 重启后任务中断，点「重试」续传", finished=time.time()); changed = True
        if changed: save_dl_state(d)
    for job in resume:
        threading.Thread(target=run_job, args=(job,), daemon=True).start()

def dl_watch():
    """后台巡检（10s 一次）：模型开了 restart_on_crash 却不在跑时自动重新拉起。"""
    while True:
        time.sleep(10)
        try:
            if not settings.get("restart_on_crash", False): continue
            mid = state.get("running")
            if not mid: continue
            pid = state.get("pid")
            if pid and port_open(settings.get("api_port", 8080)): continue  # 活着且接口就绪
            alive = False
            if psutil is not None and pid:
                try: alive = psutil.pid_exists(int(pid))
                except Exception: alive = False
            elif pid:
                r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, creationflags=NO_WINDOW)
                alive = str(pid) in r.stdout
            if alive: continue  # 进程在、接口没就绪：还在加载，等
            with lock:
                if state.get("running") != mid: continue
                stop_locked()
            log(f"restart_on_crash: {mid} 崩了，自动重新拉起")
            r = start_model(mid, switch=False, force=True)
            if r.get("ok"): log(f"restart_on_crash: {mid} 重新拉起 PID={r.get('pid')}")
            else: log(f"restart_on_crash: {mid} 重新拉起失败：{r.get('error')}")
        except Exception as e:
            log_exc("dl_watch", e)

def log(msg):
    try:
        with open(os.path.join(BASE, "tunnel-manager.log"), "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError: pass

def resolve_hf_url(job):
    """把 repo/quant/file 解析成真实下载地址；支持 HF 镜像与令牌。"""
    repo = job.get("repo", "")
    if not repo: return job.get("url", ""), job.get("token")
    base = hf_base()
    token = settings.get("hf_token") or job.get("token")
    path = job.get("file")
    if not path:
        # 按量化档选文件：优先 GGUF，其次 safetensors
        files = None
        try: files = hf_repo_files(repo, token)["files"]
        except Exception: files = []
        q = (job.get("quant") or "").upper()
        cands = [f for f in files if f.lower().endswith(".gguf") and (q in f.upper() or "Q4_K_M" in f.upper())]
        path = cands[0] if cands else (files[0] if files else None)
        if not path:
            raise RuntimeError(f"仓库 {repo} 里没找到可下载的文件（可能需要先同意协议：设置→高级 填 HF 令牌）")
    return f"{base}/{repo}/resolve/main/{urllib.parse.quote(path)}", token

def run_download(job):
    """多线程分段下载：Range 分片并行（实测单连接被 HF CDN 限速约 0.1MB/s，8 线程约 0.8MB/s+），
    每段独立 .part.segN 文件断点续传；暂停/取消靠轮询任务状态停工，保留分段文件。
    旧单文件 .part 小于首段大小时并入 seg0 续传，不丢已下进度。"""
    url, token = resolve_hf_url(job)
    job["url"] = url; job["token"] = token
    dest = job.get("dest")
    if not dest:
        mdir = settings.get("model_dir", "") or DATA
        dest = os.path.join(mdir, os.path.basename(urllib.parse.urlparse(url).path) or "model.gguf")
    job["dest"] = dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    headers = {"User-Agent": "ModelHub/3.0"}
    if token: headers["Authorization"] = f"Bearer {token}"
    # 探总大小与 Range 支持
    total = 0; range_ok = False
    try:
        req = urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"})
        with urlopen_dl(req, timeout=30) as r:
            cr = r.headers.get("Content-Range", "")
            if r.status == 206 and "/" in cr:
                total = int(cr.rsplit("/", 1)[1]); range_ok = True
            else:
                total = int(r.headers.get("Content-Length", 0))
    except Exception:
        pass
    threads = max(1, min(16, int((settings.get("downloads") or {}).get("threads", 8) or 8)))
    if not range_ok or total < 64 * 1024 * 1024 or threads == 1:
        # 小文件/不支持 Range：单线程续传（旧逻辑）
        resume = os.path.getsize(part) if os.path.exists(part) else 0
        h = dict(headers)
        if resume: h["Range"] = f"bytes={resume}-"
        req = urllib.request.Request(url, headers=h)
        with urlopen_dl(req, timeout=30) as r:
            mode = "ab" if r.status == 206 else "wb"
            if mode == "wb": resume = 0
            total = int(r.headers.get("Content-Length", 0)) + resume
            done = resume; last = 0; prev, prev_t = done, time.time()
            with open(part, mode) as f:
                while True:
                    if dl_job_status(job["id"]) in ("paused", "cancelled"): return
                    chunk = r.read(1024 * 512)
                    if not chunk: break
                    f.write(chunk); done += len(chunk)
                    if time.time() - last > 1.5:
                        last = time.time()
                        _dl_report(job["id"], done, total, (done - prev) / max(0.1, last - prev_t))
                        prev, prev_t = done, last
        os.replace(part, dest)
        _dl_done(job, total)
        return
    seg_size = (total + threads - 1) // threads
    # 旧 .part 并入 seg0
    seg0 = part + ".seg0"
    if os.path.exists(part) and not os.path.exists(seg0):
        if os.path.getsize(part) <= seg_size:
            os.replace(part, seg0)
    errors = []
    def worker(i):
        start_b = i * seg_size; end_b = min(total, start_b + seg_size) - 1
        seg = f"{part}.seg{i}"
        for attempt in range(6):
            try:
                have = os.path.getsize(seg) if os.path.exists(seg) else 0
                if have >= end_b - start_b + 1: return
                h = {**headers, "Range": f"bytes={start_b + have}-{end_b}"}
                req = urllib.request.Request(url, headers=h)
                with urlopen_dl(req, timeout=30) as r:
                    if r.status != 206: raise RuntimeError(f"Range 不支持 status={r.status}")
                    with open(seg, "ab") as f:
                        while True:
                            if dl_job_status(job["id"]) in ("paused", "cancelled"): return
                            chunk = r.read(1024 * 512)
                            if not chunk: break
                            f.write(chunk)
                if os.path.getsize(seg) >= end_b - start_b + 1: return
            except Exception as e:
                if dl_job_status(job["id"]) in ("paused", "cancelled"): return
                time.sleep(min(20, 2 ** attempt))
                if attempt == 5: errors.append(str(e))
    ths = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(threads)]
    for t in ths: t.start()
    prev, prev_t = 0, time.time()
    while any(t.is_alive() for t in ths):
        time.sleep(1.5)
        done = sum(os.path.getsize(f"{part}.seg{i}") if os.path.exists(f"{part}.seg{i}") else 0 for i in range(threads))
        now = time.time()
        _dl_report(job["id"], done, total, (done - prev) / max(0.1, now - prev_t))
        prev, prev_t = done, now
    if dl_job_status(job["id"]) in ("paused", "cancelled"): return
    if errors: raise RuntimeError("分段下载失败：" + errors[0][:200])
    done = sum(os.path.getsize(f"{part}.seg{i}") for i in range(threads))
    if done != total: raise RuntimeError(f"下载不完整 {done}/{total}，点重试续传")
    with open(dest + ".tmp", "wb") as out:
        for i in range(threads):
            with open(f"{part}.seg{i}", "rb") as f:
                while True:
                    chunk = f.read(1024 * 1024)
                    if not chunk: break
                    out.write(chunk)
    os.replace(dest + ".tmp", dest)
    for i in range(threads):
        try: os.remove(f"{part}.seg{i}")
        except Exception: pass
    _dl_done(job, total)

def _dl_report(jid, done, total, speed):
    with dl_lock:
        d = dl_state()
        for j in d["jobs"]:
            if j["id"] == jid and j.get("status") == "running":
                j.update(done=done, total=total, speed=round(speed))
        save_dl_state(d)

def _dl_done(job, total):
    with dl_lock:
        d = dl_state()
        for j in d["jobs"]:
            if j["id"] == job["id"]: j.update(status="done", done=total, total=total, finished=time.time(), speed=0)
        save_dl_state(d)
    # Every completed GGUF download must enter the local model catalogue.
    # Non-model assets (engine archives, safetensors, etc.) remain untouched.
    if str(job.get("dest") or "").lower().endswith(".gguf"):
        register_downloaded_model(job)

def run_engine_install(job):
    """下载 llama.cpp / Strata / Magnitude 引擎 zip 并解压到数据目录 engines/。"""
    import zipfile
    eng_dir = os.path.join(DATA, "engines", job["engine_id"])
    os.makedirs(eng_dir, exist_ok=True)
    zip_path = os.path.join(eng_dir, "pkg.zip")
    sub = {**job, "url": job["url"], "dest": zip_path, "register": False}
    run_download(sub)
    try:
        with zipfile.ZipFile(zip_path) as z: z.extractall(eng_dir)
    except Exception:
        pass  # 非 zip 包（如直接解压的 exe）也留着文件
    if os.path.exists(zip_path):
        try: os.remove(zip_path)
        except Exception: pass
    with dl_lock:
        d = dl_state()
        for j in d["jobs"]:
            if j["id"] == job["id"]:
                j.update(status="done", finished=time.time())
                j["installed_path"] = eng_dir
        save_dl_state(d)
    # 写进引擎注册表路径
    with lock:
        settings.setdefault("engine_paths", {})[job["engine_id"]] = eng_dir
        save("settings.json", settings)

def run_comfyui_install(job):
    import zipfile
    dest = job["dest"]
    os.makedirs(dest, exist_ok=True)
    zip_path = os.path.join(dest, "comfyui.zip")
    sub = {**job, "url": job["url"], "dest": zip_path, "register": False}
    run_download(sub)
    try:
        with zipfile.ZipFile(zip_path) as z: z.extractall(dest)
    except Exception:
        pass
    if os.path.exists(zip_path):
        try: os.remove(zip_path)
        except Exception: pass
    with dl_lock:
        d = dl_state()
        for j in d["jobs"]:
            if j["id"] == job["id"]: j.update(status="done", finished=time.time(), installed_path=dest)
        save_dl_state(d)

def run_convert(job):
    """safetensors → GGUF 转换（llama.cpp 的 convert_hf_to_gguf.py）。"""
    script = job.get("script", "")
    if not os.path.exists(script):
        raise RuntimeError(f"转换脚本不存在：{script}")
    py = job.get("python", "python")
    p = subprocess.run([py, script, job["src"], "--outtype", job.get("outtype", "f16"),
                        "--outfile", job["dest"]],
                       capture_output=True, text=True, timeout=1800, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout)[-500:])
    with dl_lock:
        d = dl_state()
        for j in d["jobs"]:
            if j["id"] == job["id"]: j.update(status="done", finished=time.time(), dest=job["dest"])
        save_dl_state(d)

def _llama_cpp_server_path():
    """Return a configured llama-server executable; never guess an install location."""
    roots = []
    configured = (settings.get("engine_paths") or {}).get("llama.cpp") or (settings.get("engine_paths") or {}).get("llama_cpp")
    if configured:
        roots.append(configured)
    for engine in ENGINES:
        identity = str(engine.get("id") or "").lower().replace("_", ".")
        if "llama" in identity:
            roots.append(engine.get("path") or "")
    for value in roots:
        if not value:
            continue
        root = Path(str(value)).expanduser()
        candidates = [root] if root.is_file() else [
            root / "llama-server.exe", root / "bin" / "llama-server.exe",
            root / "llama-server", root / "bin" / "llama-server",
        ]
        for candidate in candidates:
            if candidate.is_file() and "llama-server" in candidate.name.lower():
                return str(candidate.resolve())
    return None


def register_downloaded_model(job):
    """Register completed GGUF files and prepare a conservative llama.cpp launch plan when installed."""
    meta = job.get("meta") or {}
    source = str(meta.get("id") or job.get("url") or job.get("dest") or os.path.basename(job["dest"]))
    mid = "dl-" + re.sub(r"[^a-z0-9]+", "-", source.lower())[:40]
    if any(m["id"] == mid or os.path.normcase(os.path.abspath(m.get("file", ""))) == os.path.normcase(os.path.abspath(job["dest"])) for m in MODELS):
        return
    name = meta.get("name") or os.path.basename(job["dest"]).replace(".gguf", "")
    size = round(os.path.getsize(job["dest"]) / 2**30, 2) if os.path.exists(job["dest"]) else 0
    server = _llama_cpp_server_path()
    context = 32768 if server else 0
    command = ([server, "-m", os.path.abspath(job["dest"]), "--host", "127.0.0.1",
                "--port", "8080", "-c", str(context)] if server else None)
    MODELS.append({"id": mid, "name": name, "engine": "llama.cpp",
                   "cmd": command, "cwd": str(Path(server).parent) if server else None,
                   "file": job["dest"], "note": f"HuggingFace 下载 · {meta.get('repo','')}",
                   "size": f"{size} GiB", "size_gib": size, "tag": "新下载", "uncensored": bool(meta.get("uncensored", False)),
                   "speed": "未测速", "ctx": "32K（保守默认）" if server else "待配置 llama.cpp",
                   "ctx_tokens": context, "first_load": "未知",
                   "ram_gib": max(4, round(size * 1.2)), "vram_gib": max(4, round(size * 0.5))})
    save("models.json", {"models": MODELS})

def dl_add(job):
    with dl_lock:
        d = dl_state()
        d["jobs"] = [j for j in d["jobs"] if j.get("status") in ("done", "error", "cancelled")][-20:] + [j for j in d["jobs"] if j.get("status") in ("running", "paused")]
        job.setdefault("id", "j" + str(int(time.time() * 1000)))
        job.update(status="running", added=time.time())
        d["jobs"].append(job)
        save_dl_state(d)
        DL_THREADS.add(job["id"])
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return {"ok": True, "id": job["id"]}

def dl_retry(jid):
    """把失败/取消的任务重新排队（复用原参数，从 .part 续传）。"""
    with dl_lock:
        d = dl_state()
        job = next((j for j in d["jobs"] if j["id"] == jid), None)
        if not job: return err("任务不存在", "刷新页面再试。")
        if job.get("status") == "running": return err("该任务正在运行", "等它结束，或点「取消」。")
        job.update(status="running", error=None, finished=None)
        save_dl_state(d)
        DL_THREADS.add(jid)
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return {"ok": True, "id": jid}

def dl_cancel(jid):
    with dl_lock:
        d = dl_state()
        for j in d["jobs"]:
            if j["id"] == jid and j.get("status") == "running":
                j["status"] = "cancelled"; j["finished"] = time.time()
        save_dl_state(d)
    return {"ok": True}

def dl_pause(jid):
    with dl_lock:
        d = dl_state()
        for j in d["jobs"]:
            if j["id"] == jid and j.get("status") == "running":
                j["status"] = "paused"; j["speed"] = 0
        save_dl_state(d)
    return {"ok": True}

def dl_clear():
    with dl_lock:
        d = dl_state()
        d["jobs"] = [j for j in d["jobs"] if j.get("status") in ("running", "paused")]
        save_dl_state(d)
    return {"ok": True}

GGUF_TYPES = {0:"UINT8",1:"INT8",2:"UINT16",3:"INT16",4:"UINT32",5:"INT32",6:"FLOAT32",7:"BOOL",
              8:"STRING",9:"ARRAY",10:"STRUCTURE"}
def parse_gguf_header(path):
    """轻量读 GGUF 头：拿量化类型 / 层数 / 专家数等，供「已安装」页展示。"""
    info = {"quant": None, "layers": None, "moe": False, "experts": None, "single": True, "arch": None}
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
            if magic != b"GGUF": return info
            ver = int.from_bytes(f.read(4), "little")
            def rd_str():
                n = int.from_bytes(f.read(8), "little")
                return f.read(n).decode("utf-8", "replace")
            def rd_val(t):
                if t == 0: return int.from_bytes(f.read(1), "little")
                if t == 1: return int.from_bytes(f.read(1), "little", signed=True)
                if t == 2: return int.from_bytes(f.read(2), "little")
                if t == 3: return int.from_bytes(f.read(4), "little", signed=True)
                if t == 4: return int.from_bytes(f.read(8), "little", signed=True)
                if t == 5: return float.from_bytes(f.read(4), "little")
                if t == 6: return float.from_bytes(f.read(8), "little")
                if t == 7: return bool(int.from_bytes(f.read(1), "little"))
                if t == 8: return rd_str()
                if t == 9:  # array
                    at = int.from_bytes(f.read(4), "little"); n = int.from_bytes(f.read(8), "little")
                    return [rd_val(at) for _ in range(min(n, 512))]
                if t == 10:  # structure
                    return {rd_str(): rd_val(int.from_bytes(f.read(4), "little"))}
                return None
            def rd_kv():
                k = rd_str(); t = int.from_bytes(f.read(4), "little")
                return k, rd_val(t)
            n_kv = int.from_bytes(f.read(8), "little")
            for _ in range(min(n_kv, 400)):
                k, v = rd_kv()
                if k == "general.architecture": info["arch"] = v
                elif k.endswith(".block_count"): info["layers"] = v
                elif k.endswith(".expert_count") or k == "expert_count": info["experts"] = v
                elif k.endswith(".expert_used_count") or k.endswith(".experts_per_token"):
                    info["moe"] = True
                elif k.endswith(".embedding_length"): info["dim"] = v
            info["moe"] = info["moe"] or (info.get("experts") or 0) > 1
    except Exception:
        pass
    return info

def installed_models():
    """扫描模型目录（models.json 声明的 file 路径）+ 自动登记，返回已安装清单。
    每条带 placement（按真实 vram_gib/ram_gib 的分层判定）和实测速度，供前端判定「能跑/勉强/跑不动」。"""
    h = hw()
    out = []
    seen = set()
    for m in MODELS:
        if m["id"] in seen: continue
        seen.add(m["id"])
        exists = os.path.exists(m["file"])
        size = round(os.path.getsize(m["file"]) / 2**30, 1) if exists else 0
        pl = placement(m, h) if exists else None
        sp = [float(x) for x in re.findall(r"[\d.]+", m.get("speed", "")) if float(x) < 1000]
        out.append({"id": m["id"], "name": m["name"], "path": m["file"], "engine": m["engine"],
                    "exists": exists, "size_gib": size, "tag": m.get("tag", ""),
                    "uncensored": m.get("uncensored", False), "startable": bool(m.get("cmd")),
                    "note": m.get("note", ""), "speed": m.get("speed", ""),
                    "speed_num": max(sp) if sp else 0,
                    "vram_gib": m.get("vram_gib"), "ram_gib": m.get("ram_gib"),
                    "placement": pl})
    # 扫描模型目录里 models.json 没登记的 .gguf
    mdir = settings.get("model_dir", "")
    if mdir and os.path.isdir(mdir):
        reg_files = {os.path.basename(m["file"]).lower() for m in MODELS}
        for fn in sorted(os.listdir(mdir)):
            if not fn.lower().endswith(".gguf") or fn.lower() in reg_files: continue
            p = os.path.join(mdir, fn)
            try: sz = round(os.path.getsize(p) / 2**30, 1)
            except Exception: sz = 0
            # 未登记的文件没有实测数据：按体积估显存/内存，判定仅供参考
            probe = {"id": "scan-" + fn[:40], "vram_gib": max(2, round(sz * 0.5, 1)), "ram_gib": max(4, round(sz * 1.2, 1)),
                     "size_gib": sz, "first_load": "未知", "cmd": None}
            out.append({"id": probe["id"], "name": fn.replace(".gguf", ""), "path": p,
                        "engine": "llama.cpp", "exists": True, "size_gib": sz, "tag": "未登记",
                        "uncensored": False, "startable": False, "note": "在模型目录发现，未在 models.json 登记",
                        "speed": "未测速", "speed_num": 0,
                        "vram_gib": probe["vram_gib"], "ram_gib": probe["ram_gib"],
                        "placement": placement(probe, h)})
    return out

def gguf_inspect(path):
    if not path or not os.path.exists(path): return {"ok": False, "error": "文件不存在"}
    info = parse_gguf_header(path)
    size = round(os.path.getsize(path) / 2**30, 1)
    # 猜测量化类型：文件名优先
    mm = re.search(r"(Q\d+_[A-Z_0-9]+|UD-[A-Z0-9_]+|IQ\d+_[A-Z0-9_]+|F16|F32|BF16)", path, re.I)
    quant = mm.group(1) if mm else info.get("quant")
    return {"ok": True, "name": os.path.basename(path), "size_gib": size,
            "quant": quant or "未知", "arch": info.get("arch"),
            "layers": info.get("layers"), "moe": info.get("moe", False),
            "experts": info.get("experts"), "single_file": True,
            "vram_gib": round(size * 0.55, 1) if quant and "Q" in str(quant) else round(size, 1),
            "ram_gib": round(size * 1.1, 1)}

def import_gguf(path):
    if not path: return err("没给文件路径", "在模型页点「导入本地 GGUF」选一个 .gguf 文件。")
    path = path.strip('"')
    if not os.path.exists(path): return err("文件不存在", f"检查路径 {path} 是否还在。")
    if not path.lower().endswith(".gguf"): return err("不是 GGUF 文件", "只支持 .gguf；safetensors 先转换再导入。")
    info = gguf_inspect(path)
    if not info.get("ok"): return info
    mid = "imp-" + re.sub(r"[^a-z0-9]+", "-", os.path.basename(path).lower())[:40]
    for m in MODELS:
        if m["file"].lower() == path.lower():
            return {"ok": True, "id": m["id"], "already": True}
    size = info["size_gib"]
    MODELS.append({"id": mid, "name": info["name"].replace(".gguf", ""), "engine": "llama.cpp",
                   "cmd": None, "file": path, "note": f"本地导入 · {info.get('quant','?')}",
                   "size": f"{size} GiB", "size_gib": size, "tag": "已导入",
                   "uncensored": False, "speed": "未测速", "ctx": "未知", "ctx_tokens": 0,
                   "first_load": "未知", "ram_gib": info["ram_gib"], "vram_gib": info["vram_gib"]})
    save("models.json", {"models": MODELS})
    return {"ok": True, "id": mid, "info": info}

def remove_model(mid):
    m = next((x for x in MODELS if x["id"] == mid), None)
    if not m: return err("没找到这个模型", "刷新页面再试。")
    if state["running"] == mid:
        stop_locked()
    removed_file = None
    if m["file"] and os.path.exists(m["file"]):
        try:
            os.remove(m["file"]); removed_file = m["file"]
        except Exception: removed_file = None
    MODELS[:] = [x for x in MODELS if x["id"] != mid]
    save("models.json", {"models": MODELS})
    save("engines.json", {"engines": ENGINES})
    return {"ok": True, "removed_file": removed_file}

def open_in_explorer(path):
    if not path or not os.path.exists(path): return err("位置不存在", "文件可能被移动或删除了。")
    try:
        subprocess.Popen(["explorer", "/select,", path], creationflags=NO_WINDOW)
        return {"ok": True}
    except Exception as e:
        return err(f"打不开资源管理器：{e}", "手动打开文件夹看看。")

# ---- 对话（会话持久化到数据目录） ----
def chats_load(): return load_data("chats.json", {"sessions": []})
def chats_save(d): save_data("chats.json", d)

def chat_sessions(op):
    d = chats_load()
    if op.get("op") == "new":
        d["sessions"].append({"id": "s" + str(int(time.time()*1000)), "name": f"会话 {len(d['sessions'])+1}", "msgs": []})
    elif op.get("op") == "delete":
        sid = op.get("id")
        d["sessions"] = [s for s in d["sessions"] if s["id"] != sid] or [{"id": "s0", "name": "会话 1", "msgs": []}]
    elif op.get("op") == "rename":
        for s in d["sessions"]:
            if s["id"] == op.get("id"): s["name"] = str(op.get("name", "会话"))[:40]
    elif op.get("op") == "clear":
        for s in d["sessions"]:
            if s["id"] == op.get("id"): s["msgs"] = []
    chats_save(d)
    return {"ok": True, "sessions": d["sessions"]}

def chat_append(sid, msg):
    d = chats_load()
    for s in d["sessions"]:
        if s["id"] == sid:
            s["msgs"].append(msg)
            if len(s["msgs"]) > 400: s["msgs"] = s["msgs"][-400:]
    chats_save(d)
    return {"ok": True}

def chat_edit(sid, idx, content):
    d = chats_load()
    for s in d["sessions"]:
        if s["id"] == sid and 0 <= idx < len(s["msgs"]):
            s["msgs"][idx]["content"] = str(content)[:20000]
            if s["msgs"][idx].get("role") == "assistant": s["msgs"][idx].pop("model", None)
    chats_save(d)
    return {"ok": True}

def chat_del(sid, idx):
    d = chats_load()
    for s in d["sessions"]:
        if s["id"] == sid and 0 <= idx < len(s["msgs"]):
            s["msgs"].pop(idx)
    chats_save(d)
    return {"ok": True}

def chat_regenerate(sid, idx):
    """重新生成：删掉第 idx 条（assistant）及其前面的用户消息，返回待重发的上下文。"""
    d = chats_load()
    ctx = []
    for s in d["sessions"]:
        if s["id"] == sid:
            ctx = s["msgs"][:idx]
            s["msgs"] = s["msgs"][:idx - 1] if idx > 0 and s["msgs"][idx-1].get("role") == "user" else s["msgs"][:idx]
    chats_save(d)
    return {"ok": True, "context": ctx}

# ---- 技能 ----
def skills_load(): return load_data("skills.json", {"skills": []})
def skills_save(d): save_data("skills.json", d)

def skills_op(op):
    d = skills_load()
    if op.get("op") == "add":
        d["skills"].append({"id": "sk" + str(int(time.time()*1000)), "name": str(op.get("name",""))[:60],
                            "content": str(op.get("content",""))[:20000], "added": time.time()})
    elif op.get("op") == "delete":
        d["skills"] = [s for s in d["skills"] if s["id"] != op.get("id")]
    skills_save(d)
    return {"ok": True, "skills": d["skills"]}

# ---- Agent ----
def agent_load(): return load_data("agent.json", {"tasks": []})
def agent_save(d): save_data("agent.json", d)

def agent_op(op):
    d = agent_load()
    if op.get("op") == "new":
        d["tasks"].append({"id": "t" + str(int(time.time()*1000)), "title": str(op.get("title",""))[:80],
                           "status": "queued", "plan": [], "files": [], "msgs": [], "added": time.time()})
    elif op.get("op") == "delete":
        d["tasks"] = [t for t in d["tasks"] if t["id"] != op.get("id")]
    elif op.get("op") == "status":
        for t in d["tasks"]:
            if t["id"] == op.get("id"):
                t["status"] = str(op.get("status",""))[:20]
                if op.get("plan") is not None: t["plan"] = op["plan"][:50]
                if op.get("files") is not None: t["files"] = op["files"][:200]
    elif op.get("op") == "msg":
        for t in d["tasks"]:
            if t["id"] == op.get("id"):
                t["msgs"].append({"role": str(op.get("role","user"))[:10], "content": str(op.get("content",""))[:20000]})
    agent_save(d)
    return {"ok": True, "tasks": d["tasks"]}

def agent_run(tid, task_text):
    """用当前运行的模型执行 Agent 任务（单轮：模型决定做什么，这里只把任务交给模型并记录）。"""
    d = agent_load()
    t = next((x for x in d["tasks"] if x["id"] == tid), None)
    if not t: return err("任务不存在", "刷新页面再试。")
    if not port_open(settings.get("api_port", 8080)):
        t["status"] = "waiting"
        agent_save(d)
        return err("模型还没就绪", "先在运行页启动一个模型（建议 27B 以上、支持工具调用），再回这里继续。")
    t["status"] = "running"
    agent_save(d)
    sysmsg = ("你是本地 Agent。用户给你一个任务，工作文件夹是 " + (settings.get("work_dir") or "未设置") +
              "。你只能读写工作文件夹里的文件；执行命令、删除会先问用户。"
              "请用「计划」列出步骤，然后逐步执行。")
    r = chat([{"role": "system", "content": sysmsg}, {"role": "user", "content": task_text}])
    if r.get("ok"):
        t["msgs"].append({"role": "user", "content": task_text})
        t["msgs"].append({"role": "assistant", "content": r["reply"], "model": r.get("model","")})
        t["status"] = "done"
        agent_save(d)
        return {"ok": True, "reply": r["reply"], "seconds": r.get("seconds")}
    t["status"] = "error"; agent_save(d)
    return r

# ---- 运行设置（每模型） ----
def run_settings(mid):
    rs = settings.setdefault("run", {}).get(mid, {})
    base = {"ctx": settings.get("ctx", 131072), "thinking": settings.get("thinking", "默认"),
            "nommap": settings.get("nommap", "auto"), "restart_on_crash": settings.get("restart_on_crash", False),
            "flash_attn": settings.get("flash_attn", True), "spec_decode": settings.get("spec_decode", True)}
    return {**base, **rs}

def run_settings_save(mid, body):
    rs = settings.setdefault("run", {}).setdefault(mid, {})
    for k in ("thinking", "nommap", "accel"):
        if k in body: rs[k] = str(body[k])[:40]
    for k in ("restart_on_crash", "flash_attn", "spec_decode", "api_lan", "cpu_engine"):
        if k in body: rs[k] = bool(body[k])
    if "ctx" in body:
        try:
            v = int(body["ctx"])
            if 0 < v <= 262144: rs["ctx"] = v
        except Exception: pass
    save("settings.json", settings)
    return {"ok": True, "run": run_settings(mid)}

# ---- 推送渠道 ----
PUSH_CHANNELS = [
    {"id": "telegram", "name": "Telegram", "desc": "建 Bot 拿 token，发给 /chat_id 拿聊天 ID", "fields": ["telegram_token", "telegram_chat"]},
    {"id": "feishu", "name": "飞书", "desc": "群机器人 webhook", "fields": ["feishu_webhook"]},
    {"id": "dingtalk", "name": "钉钉", "desc": "群机器人 webhook", "fields": ["dingtalk_webhook"]},
    {"id": "ntfy", "name": "ntfy", "desc": "手机装 ntfy 应用订阅话题", "fields": ["ntfy_topic"]},
    {"id": "wechat", "name": "微信（Server酱等）", "desc": "第三方推送服务的 URL", "fields": ["wechat_url"]},
    {"id": "qq", "name": "QQ（pushplus 等）", "desc": "第三方推送服务的 URL", "fields": ["qq_url"]},
]

def push_send(channel, text):
    p = settings.get("push", {})
    try:
        if channel == "telegram" and p.get("telegram_token"):
            url = f"https://api.telegram.org/bot{p['telegram_token']}/sendMessage"
            body = json.dumps({"chat_id": p.get("telegram_chat",""), "text": text[:4000]}).encode()
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "feishu" and p.get("feishu_webhook"):
            body = json.dumps({"msg_type": "text", "content": {"text": text[:4000]}}).encode()
            req = urllib.request.Request(p["feishu_webhook"], data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "dingtalk" and p.get("dingtalk_webhook"):
            body = json.dumps({"msgtype": "text", "text": {"content": text[:4000]}}).encode()
            req = urllib.request.Request(p["dingtalk_webhook"], data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "ntfy" and p.get("ntfy_topic"):
            req = urllib.request.Request(f"https://ntfy.sh/{p['ntfy_topic']}", data=text[:4000].encode(), method="POST")
            with urllib.request.urlopen(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "wechat" and p.get("wechat_url"):
            req = urllib.request.Request(p["wechat_url"], data=text[:4000].encode())
            with urllib.request.urlopen(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "qq" and p.get("qq_url"):
            req = urllib.request.Request(p["qq_url"], data=text[:4000].encode())
            with urllib.request.urlopen(req, timeout=10) as r: return {"ok": r.status == 200}
        return err("渠道没配置", "在 定时页 → 推送渠道 里填好对应参数再试。")
    except Exception as e:
        return err(f"推送失败：{e}", "检查网络或参数；Telegram 需要能访问 api.telegram.org。")

# ---- 模型进程监控（psutil） ----
def model_proc():
    if psutil is None or not state.get("pid"): return None
    try:
        p = psutil.Process(state["pid"])
        rss = p.memory_info().rss / 2**30
        kids = p.children(recursive=True)
        total = rss
        cpu = p.cpu_percent(interval=None)
        for k in kids:
            try:
                total += k.memory_info().rss / 2**30
                cpu += k.cpu_percent(interval=None)
            except Exception: pass
        m = next((x for x in MODELS if x["id"] == state.get("running")), None)
        return {"pid": state["pid"], "name": state["running"], "rss_gib": round(total, 2),
                "cpu_pct": round(min(cpu, 1000), 1), "children": len(kids),
                # 专家/权重多走 mmap：RSS 不含文件背页，真实内存压力要加上模型文件体积
                "file_gib": m.get("size_gib") if m else None}
    except Exception:
        return None

# ================= HTML =================
HTML = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ModelHub · 本地模型中心</title>
<style>
:root{--paper:#f8f4ec;--paper2:#f1e9dc;--surface:#fffdf9;--ink:#26231e;--ink2:#5c564c;--ink3:#8a8174;
--line:#e5dbcd;--line-soft:#efe7da;--orange:#bf5a36;--orange-deep:#a44524;--orange-soft:#f7e5da;
--blue:#3e6288;--blue-soft:#eaf1f7;--green:#4d7459;--green-soft:#e6efe7;--amber:#a87b1f;--amber-soft:#fbf0d9;
--red:#b04a3a;--red-soft:#f9e7e2;--night:#1f3040;--radius:18px;
--shadow:0 30px 70px -42px rgba(57,38,22,.38);
--sans:"Segoe UI Variable Display","Microsoft YaHei UI","PingFang SC",-apple-system,sans-serif;
--serif:"Iowan Old Style",Palatino,Georgia,"Songti SC","SimSun",serif;
--mono:"Cascadia Code",Consolas,monospace;--ease:cubic-bezier(.22,.72,.22,1)}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:14px/1.65 var(--sans)}
.wrap{display:flex;min-height:100vh}
aside{width:200px;flex:0 0 200px;background:var(--paper2);border-right:1px solid var(--line-soft);padding:24px 14px;display:flex;flex-direction:column;gap:3px;position:sticky;top:0;height:100vh}
.logo{display:flex;align-items:center;gap:9px;font-family:var(--serif);font-size:20px;font-weight:700;padding:2px 10px 20px}
.logo i{display:block;width:24px;height:18px;border-radius:5px;background:linear-gradient(180deg,var(--orange) 0 33%,#e0a37e 33% 66%,var(--blue) 66%)}
nav button{display:flex;align-items:center;gap:10px;width:100%;text-align:left;background:none;border:0;border-radius:11px;padding:9px 12px;font-size:14.5px;color:var(--ink2);cursor:pointer;font-family:var(--sans);transition:background .18s var(--ease)}
nav button:hover{background:#e9dfcd}nav button.on{background:#e6dbc6;color:var(--ink);font-weight:650}
nav .ic{width:18px;text-align:center;color:var(--ink3)}
.sidefoot{margin-top:auto;font-size:12px;color:var(--ink3);padding:10px;line-height:2}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#c9bfa9;margin-right:6px}.dot.on{background:var(--green)}
main{flex:1;max-width:1080px;margin:0 auto;padding:32px 38px 64px;width:100%}
.page{display:none;animation:fade .25s var(--ease)}.page.on{display:block}
@keyframes fade{from{opacity:0;transform:translateY(4px)}to{opacity:1}}
h1{font-family:var(--serif);font-size:30px;margin:0 0 10px;font-weight:700}
h2{font-family:var(--serif);font-size:19px;margin:28px 0 14px}
.lede{color:var(--ink2);margin:0 0 24px;max-width:640px}
.steps{display:grid;grid-template-columns:1fr 1fr 1fr;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;margin-bottom:22px;box-shadow:var(--shadow)}
.step{padding:20px 24px;border-right:1px solid var(--line-soft)}.step:last-child{border:0}
.step .n{display:inline-flex;width:24px;height:24px;border-radius:50%;background:var(--orange);color:#fff;align-items:center;justify-content:center;font-size:13px;font-weight:700;margin-right:8px}
.step.done .n{background:var(--orange-soft);color:var(--orange-deep)}.step.wait .n{background:var(--paper2);color:var(--ink3)}
.step b{font-size:15.5px}.step p{margin:6px 0 0 32px;color:var(--ink3);font-size:13px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:28px;margin-bottom:22px;box-shadow:var(--shadow)}
.hero{display:grid;grid-template-columns:1.5fr 1fr;gap:38px}
.tier{display:flex;height:58px;border-radius:12px;overflow:hidden;margin:10px 0}
.tier div{padding:8px 14px;color:#fff;font-size:13px;line-height:1.35;transition:flex .4s var(--ease)}
.tier .v{background:var(--orange)}.tier .r{background:var(--blue)}
.tier .d{color:var(--ink3);background:repeating-linear-gradient(45deg,#f1eadf 0 8px,#e7decd 8px 16px)}
.tier b{display:block;font-size:14px}.cap{color:var(--ink3);font-size:12.5px}
.spec{display:grid;grid-template-columns:76px 1fr;gap:15px 16px;align-content:start;margin:0}
.spec dt{color:var(--ink3)}.spec dd{margin:0;font-weight:600;word-break:break-all}
.spec dd small{display:block;color:var(--ink3);font-weight:400}
.rowline{display:flex;align-items:center;gap:18px;background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:18px 22px;margin-bottom:12px}
.rowline.run{border-color:#bfd8c8}.grow{flex:1;min-width:0}
.mname{font-size:16px;font-weight:700}
.tag{font-size:11px;background:var(--orange-soft);color:var(--orange-deep);border-radius:99px;padding:2px 9px;margin-left:8px;vertical-align:2px}
.tag.unc{background:var(--blue-soft);color:var(--blue)}
.tag.grey{background:var(--paper2);color:var(--ink3)}
.mnote{color:var(--ink2);font-size:13px;margin-top:3px}
.mmeta{display:flex;gap:32px;margin-top:10px;color:var(--ink3);font-size:12px;flex-wrap:wrap}
.mmeta b{display:block;color:var(--ink);font-size:14px;font-family:var(--mono);font-weight:600}
.badge{font-size:12px;border-radius:99px;padding:4px 12px;background:var(--green-soft);color:var(--green);font-weight:650;white-space:nowrap}
.badge.warn{background:var(--amber-soft);color:var(--amber)}.badge.bad{background:var(--red-soft);color:var(--red)}
.badge.run{background:var(--green-soft);color:var(--green)}
.btn{background:var(--orange);color:#fff;border:0;border-radius:11px;padding:11px 20px;font-size:14px;font-weight:650;cursor:pointer;white-space:nowrap;font-family:var(--sans);transition:background .18s var(--ease)}
.btn:hover{background:var(--orange-deep)}.btn:disabled{background:#e4dccb;color:#a99c86;cursor:not-allowed}
.btn.stop{background:#fff;color:var(--red);border:1px solid #ebc9c9}
.btn.ghost{background:#fff;color:var(--ink2);border:1px solid var(--line)}
.btn.small{padding:6px 12px;font-size:12.5px;border-radius:9px}
.btn.mini{padding:3px 10px;font-size:12px;border-radius:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(305px,1fr));gap:14px}
.mcard{background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:20px;display:flex;flex-direction:column;gap:9px}
.mcard.run{border-color:#bfd8c8}
.place{font-size:12.5px;border-radius:10px;padding:9px 12px;background:var(--paper)}
.place.ok{background:var(--green-soft);color:var(--green)}.place.warn{background:var(--amber-soft);color:var(--amber)}
.place.bad{background:var(--red-soft);color:var(--red)}
.minitier{display:flex;height:10px;border-radius:5px;overflow:hidden}
.minitier .v{background:var(--orange)}.minitier .r{background:var(--blue)}
.minitier .d{background:repeating-linear-gradient(45deg,#f1eadf 0 5px,#e7decd 5px 10px)}
#chatlog,.agentlog{background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:20px;min-height:240px;white-space:pre-wrap;word-break:break-word;max-height:55vh;overflow:auto}
.chatrow{display:flex;gap:10px;margin-top:12px}
input,select,textarea{background:#fff;border:1px solid var(--line);border-radius:11px;padding:11px 14px;font-size:14px;color:var(--ink);font-family:var(--sans)}
.chatrow input,.chatrow textarea{flex:1}
.u{color:var(--orange-deep);font-weight:600}.sys{color:var(--ink3);font-size:12.5px}
.msg{margin:10px 0;padding:12px 16px;border-radius:14px;white-space:pre-wrap;word-break:break-word}
.msg.user{background:var(--orange-soft);align-self:flex-end}
.msg.assistant{background:var(--paper)}
.msg .mh{display:flex;gap:8px;align-items:center;font-size:11.5px;color:var(--ink3);margin-bottom:4px}
.msg .mh button{background:none;border:0;color:var(--ink3);cursor:pointer;font-size:11.5px;padding:0 2px}
.msg .mh button:hover{color:var(--orange-deep)}
.msgstat{font-size:11px;color:var(--ink3);margin-top:6px}
.sess{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
.sess button{border:1px solid var(--line);background:#fff;border-radius:99px;padding:5px 14px;cursor:pointer;font-family:var(--sans)}
.sess button.on{background:var(--orange-soft);border-color:var(--orange);color:var(--orange-deep);font-weight:650}
.hwgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(215px,1fr));gap:14px}
.hwgrid .card{margin:0;padding:20px}.hwgrid h3{margin:0 0 6px;font-size:12.5px;color:var(--ink3);font-weight:550}
.big{font-size:23px;font-weight:720;font-family:var(--mono)}.sub{color:var(--ink3);font-size:12.5px}
.bar{height:7px;background:var(--paper2);border-radius:4px;margin-top:12px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--blue);border-radius:4px;transition:width .5s}
.bar i.org{background:var(--orange)}
pre.log{background:var(--night);color:#d8e2ec;border-radius:14px;padding:18px;font:12px/1.6 var(--mono);max-height:340px;overflow:auto;white-space:pre-wrap;word-break:break-all}
.formrow{display:flex;align-items:center;gap:16px;margin:14px 0}.formrow label{width:150px;flex:0 0 150px;color:var(--ink2)}
.formrow output{font-family:var(--mono);min-width:70px}
input[type=range]{flex:1;accent-color:var(--orange);padding:0;border:0}
input[type=checkbox]{accent-color:var(--orange)}
table{width:100%;border-collapse:collapse}td,th{padding:10px 12px;border-bottom:1px solid var(--line-soft);text-align:left}
th{color:var(--ink3);font-weight:550;font-size:12.5px}
.empty{text-align:center;color:var(--ink3);padding:40px 20px}
.toast{position:fixed;right:24px;bottom:24px;background:var(--night);color:#fff;border-radius:14px;padding:14px 18px;max-width:420px;box-shadow:var(--shadow);display:none;z-index:9}
.toast b{display:block;margin-bottom:2px}.toast span{opacity:.85;font-size:13px}
body.dark{--paper:#1c1a17;--paper2:#24211d;--surface:#2a2722;--ink:#f0eadf;--ink2:#c9c0ae;--ink3:#9a9080;--line:#453f35;--line-soft:#37322b;--orange-soft:#4a3226;--blue-soft:#2c3a48;--green-soft:#2e3d31;--amber-soft:#453a20;--red-soft:#472e29}
body.dark input,body.dark select,body.dark textarea,body.dark .btn.ghost,body.dark .sess button,body.dark .msg.assistant{background:#211f1b;color:var(--ink)}
:focus-visible{outline:2px solid var(--orange);outline-offset:2px}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:16px}.toolbar input[type=search]{flex:1;min-width:180px}
.chip{border:1px solid var(--line);background:var(--surface);border-radius:99px;padding:7px 15px;cursor:pointer;font-family:var(--sans);color:var(--ink2)}
.chip.on{background:var(--orange-soft);border-color:var(--orange);color:var(--orange-deep);font-weight:650}
.skel{border-radius:16px;min-height:120px;background:linear-gradient(100deg,var(--paper2) 40%,var(--line-soft) 50%,var(--paper2) 60%);background-size:200% 100%;animation:sh 1.2s infinite}
@keyframes sh{to{background-position:-200% 0}}
.alertbox{display:none;background:var(--red-soft);color:var(--red);border:1px solid #ebc9c9;border-radius:14px;padding:13px 18px;margin-bottom:16px;font-weight:600}
.alertbox.on{display:block}
.setgrid{display:grid;grid-template-columns:1fr 1fr;gap:0 34px}
.switch{display:inline-flex;align-items:center;gap:9px;cursor:pointer}
.kbd{font-family:var(--mono);font-size:11.5px;background:var(--paper2);border:1px solid var(--line);border-bottom-width:2px;border-radius:6px;padding:1px 7px}
.mobilenav{display:none}
.tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);margin:0 0 18px;flex-wrap:wrap}
.tabs button{background:none;border:0;border-bottom:2px solid transparent;padding:10px 14px;font:14.5px var(--sans);color:var(--ink2);cursor:pointer}
.tabs button.on{color:var(--ink);font-weight:650;border-bottom-color:var(--orange)}
.radio{display:inline-flex;align-items:center;gap:6px;cursor:pointer;padding:4px 10px;border:1px solid var(--line);border-radius:99px;background:var(--surface)}
.radio.on{border-color:var(--orange);background:var(--orange-soft);color:var(--orange-deep);font-weight:650}
.prog{height:10px;background:var(--paper2);border-radius:5px;overflow:hidden;margin:8px 0}
.prog i{display:block;height:100%;background:var(--orange);border-radius:5px;transition:width .4s}
.jobrow{display:flex;align-items:center;gap:14px;background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:14px 18px;margin-bottom:10px}
.jobrow .grow b{font-size:13.5px}
.jobrow .grow span{display:block;font-size:12px;color:var(--ink3);font-family:var(--mono)}
.settings-cat{display:flex;flex-direction:column;gap:2px;min-width:150px}
.settings-cat button{text-align:left;background:none;border:0;border-radius:10px;padding:8px 12px;font:13.5px var(--sans);color:var(--ink2);cursor:pointer}
.settings-cat button.on{background:var(--paper2);color:var(--ink);font-weight:650}
.settings-body{flex:1}
.settings-wrap{display:flex;gap:34px}
.modebar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.modebar button{border:1px solid var(--line);background:var(--surface);border-radius:99px;padding:6px 14px;cursor:pointer;font:13px var(--sans);color:var(--ink2)}
.modebar button.on{background:var(--orange-soft);border-color:var(--orange);color:var(--orange-deep);font-weight:650}
.hfcard{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:10px}
.hfcard b{font-size:14px}
.hfcard .files{font:12px var(--mono);color:var(--ink3);margin-top:8px;max-height:120px;overflow:auto}
.hfcard .files a{color:var(--blue);text-decoration:none;cursor:pointer}
.joberr{font-size:12px;color:var(--red);margin-top:4px}
@media(max-width:820px){.setgrid{grid-template-columns:1fr}.formrow{flex-wrap:wrap}.formrow label{width:100%}
.rowline{flex-wrap:wrap}.chatrow{flex-wrap:wrap}.chatrow input{flex:1 1 100%}
.settings-wrap{flex-direction:column}
.mobilenav{display:flex;position:fixed;left:0;right:0;bottom:0;background:var(--surface);border-top:1px solid var(--line);z-index:8;overflow-x:auto;padding:6px 4px calc(6px + env(safe-area-inset-bottom))}
.mobilenav button{flex:1 0 auto;background:none;border:0;font-family:var(--sans);font-size:12px;color:var(--ink2);padding:7px 9px;border-radius:9px;cursor:pointer}
.mobilenav button.on{background:var(--orange-soft);color:var(--orange-deep);font-weight:700}
main{padding-bottom:96px}}
@media(max-width:820px){aside{display:none}.hero{grid-template-columns:1fr}main{padding:20px}.steps{grid-template-columns:1fr}.step{border-right:0;border-bottom:1px solid var(--line-soft)}}
/* contrast fix 20261219: buttons/nav visible in light+dark */
button{color:inherit}
nav button{color:var(--ink2)}nav button:hover{background:#eadfc9;color:var(--ink)}
nav button.on{background:var(--orange-soft);color:var(--orange-deep);font-weight:700;box-shadow:inset 3px 0 0 var(--orange)}
nav button.on .ic{color:var(--orange-deep)}
.btn.ghost{background:var(--surface);color:var(--ink);border:1px solid #cdbfa5}
.btn.ghost:hover{background:var(--paper2);color:var(--ink)}
.btn.stop{background:var(--surface);color:var(--red);border:1px solid #d9a49a}
.btn.stop:hover{background:var(--red-soft);color:var(--red)}
.btn:disabled{background:#e7ddcb;color:#7d7261}
.sess button,.chip,.modebar button,.radio{color:var(--ink2)}
.sess button.on,.chip.on,.modebar button.on,.radio.on{color:var(--orange-deep)}
.settings-cat button.on{background:var(--orange-soft);color:var(--orange-deep)}
input,select,textarea{color:var(--ink)}input::placeholder,textarea::placeholder{color:var(--ink3);opacity:1}
body.dark nav button:hover{background:#332e27;color:var(--ink)}
body.dark nav button.on{background:#4a3226;color:#f3c6ae}
body.dark nav button.on .ic{color:#f3c6ae}
body.dark .btn.ghost,body.dark .btn.stop{background:#211f1b}
body.dark .btn.ghost{color:var(--ink);border-color:#5a5144}
body.dark .btn.stop{color:#f0a08f;border-color:#7a4a40}
body.dark .btn:disabled{background:#37322b;color:#a89a85}
body.dark .settings-cat button.on{background:#4a3226;color:#f3c6ae}

/* ===== rebuild 20261219: full contrast layer, every control visible ===== */
:root{color-scheme:light}
body{color:#26231e}
button{color:#26231e;font-family:var(--sans)}
a{color:#2f5173}
nav button{color:#4a443a}
nav button .ic{color:#7a6f5e}
nav button:hover{background:#eadfc9;color:#26231e}
nav button.on{background:#f3ddc9;color:#8f3a1c;font-weight:700;box-shadow:inset 3px 0 0 #bf5a36}
nav button.on .ic{color:#8f3a1c}
.btn{background:#bf5a36;color:#ffffff;border:1px solid #a44524}
.btn:hover{background:#a44524;color:#ffffff}
.btn.ghost{background:#fffdf9;color:#26231e;border:1.5px solid #b8a888}
.btn.ghost:hover{background:#f1e9dc;color:#26231e}
.btn.stop{background:#fffdf9;color:#9c3524;border:1.5px solid #c98a7a}
.btn.stop:hover{background:#f9e7e2;color:#9c3524}
.btn:disabled{background:#e7ddcb;color:#6f6455;border-color:#d8cbb2;opacity:1}
.tabs button{color:#4a443a}
.tabs button.on{color:#26231e;border-bottom-color:#bf5a36}
.chip,.sess button,.modebar button,.radio,.settings-cat button,.mobilenav button{color:#4a443a;background:#fffdf9;border-color:#cdbfa5}
.settings-cat button,.mobilenav button{background:transparent;border-color:transparent}
.chip.on,.sess button.on,.modebar button.on,.radio.on,.settings-cat button.on,.mobilenav button.on{background:#f7e5da;color:#8f3a1c;border-color:#bf5a36;font-weight:700}
input,select,textarea{background:#ffffff;color:#26231e;border:1.5px solid #cdbfa5}
input::placeholder,textarea::placeholder{color:#7a6f5e;opacity:1}
select option{color:#26231e;background:#ffffff}
.msg .mh button{color:#6f6455}
.tag{color:#8f3a1c}.tag.unc{color:#2f5173}.tag.grey{color:#5c564c}
body.dark{color-scheme:dark;color:#f0eadf}
body.dark button{color:#f0eadf}
body.dark nav button{color:#d8cfbc}
body.dark nav button .ic{color:#b3a78f}
body.dark nav button:hover{background:#332e27;color:#f0eadf}
body.dark nav button.on{background:#4a3226;color:#f6cdb2}
body.dark nav button.on .ic{color:#f6cdb2}
body.dark .btn{color:#ffffff}
body.dark .btn.ghost{background:#211f1b;color:#f0eadf;border-color:#6b5f4c}
body.dark .btn.ghost:hover{background:#2a2722;color:#f0eadf}
body.dark .btn.stop{background:#211f1b;color:#f0a08f;border-color:#8a5548}
body.dark .btn:disabled{background:#37322b;color:#b3a78f}
body.dark .tabs button{color:#d8cfbc}
body.dark .tabs button.on{color:#f0eadf}
body.dark .chip,body.dark .sess button,body.dark .modebar button,body.dark .radio{color:#d8cfbc;background:#211f1b;border-color:#6b5f4c}
body.dark .settings-cat button,body.dark .mobilenav button{color:#d8cfbc;background:transparent}
body.dark .chip.on,body.dark .sess button.on,body.dark .modebar button.on,body.dark .radio.on,body.dark .settings-cat button.on,body.dark .mobilenav button.on{background:#4a3226;color:#f6cdb2;border-color:#bf5a36}
body.dark input,body.dark select,body.dark textarea{background:#211f1b;color:#f0eadf;border-color:#6b5f4c}
body.dark input::placeholder,body.dark textarea::placeholder{color:#a89a85}
body.dark a{color:#9fc0dd}
</style></head><body>
<div class="wrap">
<aside><div class="logo"><i></i>ModelHub</div><nav id="nav"></nav>
<div class="sidefoot">
<div><span class="dot" id="d3425"></span>3425 Hermes 网关 <span id="s3425">检测中</span></div>
<div><span class="dot" id="d8080"></span>8080 本地模型 <span id="s8080">未启动</span></div>
<div>9850X3D · 5060 Ti 8G · 32G</div>
</div></aside>
<main>
<section class="page on" id="p-overview">
<div class="steps">
<div class="step done"><span class="n">✓</span><b>检测硬件</b><p>已完成</p></div>
<div class="step done"><span class="n">✓</span><b>推理引擎就绪</b><p id="stepEng">Basalt / Strata / llama.cpp</p></div>
<div class="step wait" id="step3"><span class="n">3</span><b>选一个模型</b><p id="step3p">从下面的推荐里选一个</p></div>
</div>
<div class="card hero"><div>
<h1 id="heroTitle">流畅运行 35B 以内的模型</h1>
<p class="lede" id="heroLede">显存不够时，模型会自动分到内存和硬盘继续跑 —— 专家放内存的 MoE 模型最大能跑约 24 万上下文，只是更慢。</p>
<div class="tier"><div class="v" id="tierV" style="flex:0 0 20%"><b>显卡</b>8 GB</div><div class="r" id="tierR" style="flex:1"><b>内存</b>32 GB</div><div class="d" style="flex:0 0 18%"><b>硬盘</b>兜底</div></div>
<div class="cap" id="tierCap">模型先放进显存，放不下的部分依次放到内存、硬盘。越靠左越快。</div>
</div>
<dl class="spec">
<dt>显卡</dt><dd><span id="spGpu">RTX 5060 Ti</span><small id="spVram">—</small></dd>
<dt>处理器</dt><dd>Ryzen 7 9850X3D<small>8 核 16 线程</small></dd>
<dt>内存</dt><dd><span id="spRam">32 GB DDR5</span><small id="spRamFree">—</small></dd>
<dt>模型盘</dt><dd>D:<small id="spDisk">—</small></dd>
<dt>上次模型</dt><dd id="spLast">—</dd>
</dl></div>
<h2>为这台电脑推荐 <a href="javascript:go(1)" style="font-size:13px;color:var(--blue);font-weight:400">全部模型 →</a></h2>
<div class="toolbar"><button class="btn ghost" onclick="redetect()">↻ 重新检测硬件</button>
<span class="cap" id="recNote">按当前空闲显存/内存、实测速度和上次模型排序；速度只显实测值，不报预计。</span></div>
<div id="rec"><div class="skel"></div></div>
</section>

<section class="page" id="p-models"><h1>模型</h1>
<p class="lede">推荐模型来自内置商店（可下载），已安装的就是这台电脑上的模型文件。切换模型会自动停旧的、释放显存。</p>
<div class="toolbar" style="justify-content:space-between">
<div></div>
<button class="btn ghost" onclick="importDialog()">导入本地 GGUF</button>
</div>
<div class="tabs" id="mTabs">
<button class="on" data-mt="rec" onclick="setMtab('rec')">推荐模型</button>
<button data-mt="inst" onclick="setMtab('inst')">已安装</button>
<button data-mt="unc" onclick="setMtab('unc')">无审查模型</button>
<button data-mt="img" onclick="setMtab('img')">画图 / 视频模型</button>
<button data-mt="hf" onclick="setMtab('hf')">搜索 HuggingFace</button>
</div>
<div id="mtab-rec">
<div class="toolbar" id="recChips">
<button class="chip on" data-tag="" onclick="setRecTag('')">全部</button>
<button class="chip" data-tag="适合我的电脑" onclick="setRecTag('适合我的电脑')">适合我的电脑</button>
<button class="chip" data-tag="对话" onclick="setRecTag('对话')">对话</button>
<button class="chip" data-tag="编程" onclick="setRecTag('编程')">编程</button>
<button class="chip" data-tag="看图" onclick="setRecTag('看图')">看图</button>
<button class="chip" data-tag="推理" onclick="setRecTag('推理')">推理</button>
</div>
<div class="grid" id="recGrid"><div class="skel"></div><div class="skel"></div></div>
</div>
<div id="mtab-inst" style="display:none">
<div class="card" style="padding:20px 24px">
<div style="display:flex;gap:14px;align-items:center">
<input type="text" id="importPath" placeholder="选 .gguf 文件导入，自动识别量化和需要的显存" style="flex:1">
<button class="btn" onclick="importFile()">选择文件…</button>
</div>
<p class="cap" style="margin:10px 0 0">选择 .gguf 文件导入，自动识别量化和需要的显存。分卷文件选第一卷即可；同目录的 mmproj 会自动识别为看图组件。</p>
</div>
<div class="grid" id="instGrid"></div>
</div>
<div id="mtab-unc" style="display:none">
<p class="cap" style="margin:0 0 14px">多厂商无审查模型目录（SC117 / huihui-ai / mlabonne / DavidAU / TheDrummer 等，仓库已核实）。GGUF 可直接下载；标注「原仓」的是 safetensors，需转 GGUF 才能跑。</p>
<div class="grid" id="uncGrid"></div></div>
<div id="mtab-img" style="display:none"><div class="grid" id="imgGrid"></div></div>
<div id="mtab-hf" style="display:none">
<div class="toolbar"><input type="search" id="hfq" placeholder="搜索模型名，或粘贴 HuggingFace 模型链接…" onkeydown="if(event.key==='Enter')hfSearch()">
<button class="btn" onclick="hfSearch()">搜索</button></div>
<p class="cap" style="margin:0 0 14px">输入模型名字搜索 HuggingFace 上的 GGUF 模型，例如 qwen3.8、gemma-4、glm；也可以直接粘贴模型页链接。</p>
<div id="hfResults"><div class="empty">还没有搜索。输入关键词试试。</div></div>
</div>
</section>

<section class="page" id="p-run"><h1>运行</h1>
<p class="lede">当前模型、接口状态和日志都在这。参数改完下次启动生效。</p>
<div class="card"><dl class="spec">
<dt>运行中</dt><dd id="runName">无</dd>
<dt>启动来源</dt><dd id="runSrc">—</dd>
<dt>模型接口</dt><dd>127.0.0.1:8080 <small id="run8080">未启动</small></dd>
<dt>Hermes 网关</dt><dd>3425 <small id="run3425">检测中（勿停）</small></dd>
<dt>引擎</dt><dd id="runEngine">—</dd>
</dl>
<div class="formrow"><label>上下文长度</label><input type="range" id="setCtx" min="8192" max="262144" step="8192"><output id="outCtx"></output></div>
<div class="formrow"><label>温度</label><input type="range" id="setTemp" min="0" max="1.5" step="0.1"><output id="outTemp"></output></div>
<div class="formrow"><label>单次输出上限</label><input type="range" id="setMax" min="256" max="8192" step="256"><output id="outMax"></output></div>
<div class="toolbar" id="presets">
<button class="chip" data-preset="fast" onclick="applyPreset('fast')">快 · 32K</button>
<button class="chip" data-preset="long" onclick="applyPreset('long')">长 · 128K</button>
<button class="chip" data-preset="extreme" onclick="applyPreset('extreme')">极限 · 24万</button>
<span class="cap" id="presetNote"></span></div>
<button class="btn" onclick="saveSettings()">保存参数</button>
<button class="btn stop" onclick="stop()">停止当前模型</button>
</div>
<h2>运行日志</h2><pre class="log" id="logTail">暂无日志</pre>
<button class="btn ghost" onclick="loadLogs()">刷新日志</button></section>

<section class="page" id="p-chat"><h1>对话</h1>
<p class="lede">直接跟本地模型聊，数据不出这台电脑。可以开多个会话。</p>
<div class="modebar" id="chatModes">
<button class="on" data-mode="chat" onclick="setChatMode('chat')">对话</button>
<button data-mode="image" onclick="setChatMode('image')">画图</button>
<button data-mode="video" onclick="setChatMode('video')">视频</button>
</div>
<div class="sess" id="sess"></div>
<div class="toolbar">
<button class="btn ghost" onclick="exportChat()">导出当前会话（Markdown）</button>
<button class="btn ghost" onclick="clearChat()">清空当前会话</button>
<button class="btn ghost" onclick="delSess()">删除当前会话</button></div>
<details class="card" style="padding:16px 20px"><summary style="cursor:pointer;font-weight:650">系统提示词（每轮对话自动带上）</summary>
<textarea id="sysPrompt" rows="3" style="width:100%;margin-top:12px" placeholder="比如：你是一个乐于助人的本地 AI 助手，回答简洁准确。"></textarea>
<div class="toolbar" style="margin:10px 0 0"><button class="btn" onclick="saveSysPrompt()">保存系统提示词</button>
<span class="cap">留空则不发送系统提示词。最长 4000 字。</span></div></details>
<div id="chatlog"></div>
<div class="chatrow">
<textarea id="msg" rows="1" placeholder="输入消息，回车发送（Shift+回车换行）；画图/视频模式描述画面" onkeydown="chatKey(event)"></textarea>
<button class="btn" onclick="send()">发送</button></div></section>

<section class="page" id="p-agent"><h1>Agent</h1>
<p class="lede">让模型自己规划、读写文件、跑任务 —— 这活由模型干，ModelHub 负责给它供模型。</p>
<div class="card"><dl class="spec">
<dt>当前后端</dt><dd id="agentBackend">—</dd>
<dt>工作文件夹</dt><dd id="agentWork">—</dd>
<dt>权限</dt><dd id="agentPerm">—</dd>
</dl>
<div class="toolbar">
<input type="text" id="agentWorkInput" placeholder="工作文件夹，如 D:\ModelHub" style="flex:1">
<button class="btn ghost" onclick="saveAgentWork()">保存</button>
</div>
</div>
<div class="card">
<div style="display:flex;gap:10px;margin-bottom:12px">
<button class="btn" onclick="agentNew()">+ 新任务</button>
<button class="btn ghost" onclick="agentPermCycle()">切换权限</button>
</div>
<div id="agentTasks" class="empty">还没有任务。描述一个任务交给 Agent。</div>
</div>
<div class="card">
<div class="chatrow" style="margin:0">
<textarea id="agentInput" rows="2" placeholder="描述任务，比如：整理这个文件夹，按文件类型分到子文件夹" style="flex:1"></textarea>
<button class="btn" onclick="agentSend()">发送</button></div>
<p class="cap" style="margin:8px 0 0">只能读写工作文件夹里的文件；执行命令、删除会先问你。长任务建议 27B 以上、支持工具调用的模型。</p>
</div>
<h2>任务记录</h2>
<div class="agentlog" id="agentLog">还没有任务</div>
</section>

<section class="page" id="p-schedule"><h1>定时</h1>
<p class="lede">本地定时清单。到时间自动让模型完成任务，结果可以推送到手机。ModelHub 开着就会执行；错过的任务打开后补跑。</p>
<div class="card">
<div class="chatrow" style="margin:0 0 14px"><input id="schWhen" placeholder="什么时候，如：每天 09:00" style="flex:0 0 190px">
<input id="schWhat" placeholder="干什么，如：汇总昨天的日志"><button class="btn" onclick="addSched()">添加</button></div>
<table><thead><tr><th>时间</th><th>任务</th><th></th></tr></thead><tbody id="schBody"></tbody></table>
</div>
<div class="card"><h2 style="margin-top:0">推送渠道</h2>
<p class="lede">定时任务完成后把结果推到手机。填好对应渠道的参数即可。</p>
<div id="pushForms"></div>
<div class="toolbar" style="margin-top:10px"><button class="btn" onclick="savePush()">保存推送配置</button>
<button class="btn ghost" onclick="testPush()">发一条测试</button></div>
</div>
<div class="toolbar">
<button class="btn ghost" onclick="exampleSched('每天 09:00','汇总昨天的日志')">示例：每日日志</button>
<button class="btn ghost" onclick="exampleSched('每周一 08:00','生成上周工作周报')">示例：周报</button>
<button class="btn ghost" onclick="exampleSched('每天 20:00','检查模型文件完整性')">示例：完整性检查</button>
</div>
</section>

<section class="page" id="p-image"><h1>画图</h1>
<p class="lede">本地画图走 ComfyUI。装好并启动后，这里会自动探测到。</p>
<div class="card" id="comfyCard">正在探测 ComfyUI（127.0.0.1:8188）…</div></section>

<section class="page" id="p-video"><h1>视频</h1>
<p class="lede">本地视频生成同样走 ComfyUI 工作流（Wan2.2 等）。8G 显存建议 480P、分批生成。</p>
<div class="card" id="comfyCard2">正在探测 ComfyUI（127.0.0.1:8188）…</div></section>

<section class="page" id="p-monitor"><h1>监测</h1>
<p class="lede">硬件实时状态，每 3 秒刷新。曲线是最近几分钟的走势。</p>
<div class="alertbox" id="alertBox"></div>
<div class="card" id="procCard"><h3 style="margin:0 0 6px;font-size:12.5px;color:var(--ink3)">模型进程</h3><div class="sub" id="procInfo">现在没有运行模型。启动对话模型后，这里会显示它占用的资源。</div></div>
<div class="hwgrid">
<div class="card"><h3>显卡</h3><div class="big" id="gpu">—</div><div class="sub" id="gpuSub">—</div><div class="bar"><i class="org" id="gpuBar" style="width:0"></i></div><div class="sub" id="gpuTemp" style="margin-top:8px"></div></div>
<div class="card"><h3>显存 VRAM</h3><div class="big" id="vram">—</div><div class="sub">MiB</div><div class="bar"><i class="org" id="vramBar" style="width:0"></i></div></div>
<div class="card"><h3>内存 RAM</h3><div class="big" id="ram">—</div><div class="sub" id="ramSub">—</div><div class="bar"><i id="ramBar" style="width:0"></i></div></div>
<div class="card"><h3>CPU</h3><div class="big" id="cpu">—</div><div class="sub" id="cpuSub">—</div></div>
<div class="card"><h3>温度</h3><div class="big" id="temp">—</div><div class="sub">GPU °C</div></div>
<div class="card"><h3>D 盘剩余</h3><div class="big" id="disk">—</div><div class="sub">GiB 可用</div></div>
</div>
<div class="card" style="margin-top:14px"><h3 style="margin:0 0 10px;color:var(--ink3);font-size:12.5px">GPU 利用率 / 显存占用走势</h3>
<canvas id="chart" width="960" height="180" style="width:100%;height:180px"></canvas></div>
<div class="card"><h2 style="margin-top:0">告警阈值</h2>
<p class="lede">超过阈值时监测页顶部红条提醒，并弹一次通知。阈值存在设置里。</p>
<div class="setgrid">
<div class="formrow"><label>显存占用 %</label><input type="number" id="alVram" min="50" max="100" step="1"></div>
<div class="formrow"><label>空闲内存低于 GiB</label><input type="number" id="alRam" min="0.5" max="16" step="0.5"></div>
<div class="formrow"><label>GPU 温度 °C</label><input type="number" id="alTemp" min="60" max="100" step="1"></div>
<div class="formrow"><label>GPU 利用率 %</label><input type="number" id="alUtil" min="50" max="100" step="1"></div>
</div><button class="btn" onclick="saveAlerts()">保存阈值</button></div></section>

<section class="page" id="p-downloads"><h1>下载管理</h1>
<p class="lede">多线程分段下载（单连接被 HF CDN 限速，分段并行加速），支持暂停、断点续传、取消。镜像与代理在这里设置，保存后新任务生效。</p>
<div class="card" style="padding:20px 24px;margin-bottom:16px">
<div class="formrow"><label>镜像源</label>
<select id="dlMirror" style="flex:1;padding:8px 10px">
<option value="hf-mirror">hf-mirror.com（国内镜像，推荐）</option>
<option value="official">huggingface.co（官方）</option>
<option value="auto">自动探测</option></select></div>
<div class="formrow"><label>下载代理</label><input type="text" id="dlProxy" style="flex:1" placeholder="留空直连；如 http://127.0.0.1:7890（N100 mihomo）"></div>
<div class="formrow"><label>已存代理</label><select id="dlProxyList" style="flex:1;padding:8px 10px" onchange="if(this.value)$('dlProxy').value=this.value"></select>
<button class="btn ghost small" onclick="addProxy()">添加代理</button>
<button class="btn ghost small" onclick="testProxy()">测试连接</button></div>
<div class="formrow"><label>下载线程</label>
<select id="dlThreads" style="flex:1;padding:8px 10px">
<option value="1">1（单线程）</option><option value="4">4</option><option value="8" selected>8（推荐）</option><option value="12">12</option><option value="16">16</option></select></div>
<div class="toolbar" style="margin:12px 0 0"><button class="btn" onclick="saveDlSettings()">保存下载设置</button>
<span class="cap" id="dlSetNote"></span></div>
</div>
<h2>任务列表</h2>
<div id="dlList"><div class="empty">暂无下载任务。到「模型 → 推荐模型 / 无审查模型」点下载。</div></div>
<div class="toolbar"><button class="btn ghost small" onclick="dlClearDone()">清除已完成</button></div>
</section>

<section class="page" id="p-settings"><h1>设置</h1>
<div class="settings-wrap">
<div class="settings-cat" id="setCat">
<button class="on" data-cat="general" onclick="setCat('general')">常规</button>
<button data-cat="gpu" onclick="setCat('gpu')">模型与显卡</button>
<button data-cat="engine" onclick="setCat('engine')">推理引擎</button>
<button data-cat="member" onclick="setCat('member')">会员与下载</button>
<button data-cat="api" onclick="setCat('api')">第三方 API</button>
<button data-cat="adv" onclick="setCat('adv')">高级</button>
<button data-cat="about" onclick="setCat('about')">关于</button>
</div>
<div class="settings-body">
<div id="cat-general">
<div class="card"><h2 style="margin-top:0">常规</h2><div class="setgrid">
<div class="formrow"><label>外观</label><select id="setTheme" onchange="applyTheme(this.value)">
<option value="light">浅色（默认）</option><option value="dark">深色</option><option value="auto">跟随系统</option></select></div>
<div class="formrow"><label>字体大小</label><input type="range" id="setFont" min="0.85" max="1.3" step="0.05" oninput="applyFont(this.value)"><output id="outFont"></output></div>
<div class="formrow"><label>回答时滚动</label><select id="setScroll"><option value="bottom">跟随到最底部</option><option value="top">停在问题开头</option></select></div>
<div class="formrow"><label>界面语言</label><select id="setLang"><option value="auto">跟随系统（简体中文）</option><option value="zh">简体中文</option><option value="en">English（实验）</option></select></div>
<div class="formrow"><label>开机自启</label><label class="switch"><input type="checkbox" id="setAutostart"> 开机/登录后自动启动 ModelHub（无黑窗）</label></div>
<div class="formrow"><label>最小化到托盘</label><label class="switch"><input type="checkbox" id="setTray"> 点「—」最小化时只在系统托盘显示图标</label></div>
<div class="formrow"><label>点 ✕ 关闭窗口时</label><select id="setClose"><option value="exit">直接退出</option><option value="tray">最小化到托盘</option></select></div>
<div class="formrow"><label>登录自启说明</label><span class="cap">计划任务 ModelHubWebUI 控制；部署时由 deploy.ps1 创建。</span></div>
</div></div>
</div>
<div id="cat-gpu" style="display:none">
<div class="card"><h2 style="margin-top:0">模型与显卡</h2><div class="setgrid">
<div class="formrow"><label>模型目录</label><input type="text" id="setModelDir" style="flex:1"></div>
<div class="formrow"><label>作品保存位置</label><input type="text" id="setArtDir" style="flex:1" placeholder="留空用默认位置"></div>
<div class="formrow"><label>默认上下文</label><input type="number" id="setCtxNum" min="8192" max="262144" step="8192"></div>
<div class="formrow"><label>默认温度</label><input type="number" id="setTempNum" min="0" max="2" step="0.1"></div>
<div class="formrow"><label>默认输出上限</label><input type="number" id="setMaxNum" min="64" max="16384" step="64"></div>
</div>
<div class="card" style="margin-top:16px;padding:18px 20px">
<b>显卡检测</b>
<p class="cap" id="gpuDetect" style="margin:8px 0">检测中…</p>
<div class="formrow" style="margin:10px 0 0"><label>推理加速方式</label><select id="setAccel" style="flex:1">
<option value="auto">自动（推荐）</option><option value="cuda">CUDA（N 卡）</option><option value="vulkan">Vulkan</option><option value="cpu">CPU</option></select></div>
<p class="cap">自动选得不对时改这里。保存后到「推理引擎」重新安装对应的引擎。</p>
</div>
<div class="toolbar" style="margin-top:14px"><button class="btn" onclick="saveGpuSettings()">保存设置</button>
<button class="btn ghost" onclick="loadSettings()">放弃修改</button></div>
</div>
</div>
<div id="cat-engine" style="display:none">
<div class="card"><h2 style="margin-top:0">推理引擎</h2>
<div id="engineList"></div>
<div class="setgrid" style="margin-top:16px">
<div class="formrow"><label>本地 API 端口</label><input type="number" id="setApiPort" min="1024" max="65535"></div>
<div class="formrow"><label>使用 CPU 版引擎</label><label class="switch"><input type="checkbox" id="setCpuEngine"> 显卡驱动太旧、引擎一启动就退出时打开</label></div>
</div>
<p class="cap">路径写回 settings.json；引擎本体位置变了改这里，不用改代码。注册表：engines.json / models.json。</p>
<div class="toolbar" style="margin-top:12px"><button class="btn" onclick="saveEngineSettings()">保存设置</button></div>
</div>
</div>
<div id="cat-member" style="display:none">
<div class="card"><h2 style="margin-top:0">会员与下载</h2>
<p class="lede">下载服务：免费用户直连 HuggingFace；填了镜像/令牌后走镜像。高速下载为可选会员权益（本机部署不收费）。</p>
<div class="formrow"><label>HuggingFace 镜像</label><input type="text" id="setHfMirror" style="flex:1" placeholder="留空 = 官方地址，如 https://hf-mirror.com"></div>
<div class="formrow"><label>HuggingFace 令牌</label><input type="password" id="setHfToken" style="flex:1" placeholder="下载需要同意协议的模型时才需要"></div>
<div class="formrow"><label>GitHub 下载前缀</label><input type="text" id="setGhPrefix" style="flex:1" placeholder="从 GitHub 官方下载引擎时加的代理前缀（可选）"></div>
<div class="toolbar" style="margin-top:10px"><button class="btn" onclick="saveMemberSettings()">保存设置</button></div>
</div>
</div>
<div id="cat-api" style="display:none">
<div class="card"><h2 style="margin-top:0">第三方 API</h2>
<p class="lede">Key 只保存在这台电脑上。本地模型显存不够时，可以接入 Claude、DeepSeek、通义千问、Kimi、智谱等大模型 API。</p>
<div id="tpList"></div>
<div class="toolbar" style="margin-top:12px"><button class="btn ghost" onclick="tpAdd()">＋ 添加 API</button>
<button class="btn" onclick="saveTp()">保存</button></div>
</div>
</div>
<div id="cat-adv" style="display:none">
<div class="card"><h2 style="margin-top:0">高级</h2>
<div class="setgrid">
<div class="formrow"><label>数据目录</label><input type="text" value="D:\ModelHub\webui" readonly style="flex:1"></div>
<div class="formrow"><label>Hermes 网关端口</label><input type="number" id="setGwPort" min="1024" max="65535"></div>
</div>
<p class="cap">设置、对话记录、下载队列、技能、Agent 记录都保存在 webui 目录。引擎路径在「推理引擎」里改。</p>
<div class="toolbar" style="margin-top:12px"><button class="btn" onclick="saveAdvSettings()">保存</button></div>
</div>
<div class="card"><h2 style="margin-top:0">运行参数（每模型）</h2>
<div class="formrow"><label>思考模式</label>
<span id="thinkRadio">
<label class="radio" data-th="关"><input type="radio" name="th" value="关">关</label>
<label class="radio" data-th="低"><input type="radio" name="th" value="低">低</label>
<label class="radio" data-th="中"><input type="radio" name="th" value="中">中</label>
<label class="radio" data-th="高"><input type="radio" name="th" value="高">高</label>
<label class="radio on" data-th="默认"><input type="radio" name="th" value="默认" checked>默认</label>
</span></div>
<p class="cap">先想再答，更准但更慢（支持的模型才有效）。</p>
<div class="formrow"><label>加载方式</label>
<span id="nommapRadio">
<label class="radio" data-nm="never"><input type="radio" name="nm" value="never">不加（保留 mmap）</label>
<label class="radio" data-nm="always"><input type="radio" name="nm" value="always">总是加 --no-mmap</label>
<label class="radio on" data-nm="auto"><input type="radio" name="nm" value="auto" checked>自动（内存放得下时加）</label>
</span></div>
<p class="cap">--no-mmap：启动时整块读进内存，加载更快；保留 mmap：按需读取，省内存但首次回答可能慢。</p>
<div class="formrow"><label>崩溃自动重启</label><label class="switch"><input type="checkbox" id="setRestart"> 模型崩溃后自动重启</label></div>
<div class="formrow"><label>Flash Attention</label><label class="switch"><input type="checkbox" id="setFlash"> 开</label></div>
<div class="formrow"><label>投机解码</label><label class="switch"><input type="checkbox" id="setSpec"> 开</label></div>
<div class="formrow"><label>局域网 API</label><label class="switch"><input type="checkbox" id="setLan"> 让手机、其他电脑通过局域网调用</label></div>
<div class="toolbar" style="margin-top:10px"><button class="btn" onclick="saveRunSettings()">保存运行参数</button>
<button class="btn ghost" onclick="restoreRunDefaults()">恢复默认</button></div>
</div>
<div class="card"><h2 style="margin-top:0">技能</h2>
<p class="lede">给 Agent 加固定指令：技能内容会随任务一起发给模型。</p>
<div id="skillList"></div>
<div class="toolbar" style="margin-top:10px">
<input type="text" id="skillName" placeholder="技能名，如：代码风格" style="flex:0 0 180px">
</div>
<textarea id="skillContent" rows="3" placeholder="技能内容，比如：回答代码问题时优先用 Python 3.12 风格…" style="width:100%"></textarea>
<div class="toolbar" style="margin-top:10px"><button class="btn" onclick="addSkill()">添加技能</button></div>
</div>
</div>
<div id="cat-about" style="display:none">
<div class="card"><h2 style="margin-top:0">关于</h2>
<div style="font-size:15px"><b>ModelHub</b> <span class="badge">v3.0</span></div>
<p class="lede" style="margin:12px 0">本地大模型启动器 · 一键下载、自动适配硬件、离线对话</p>
<dl class="spec">
<dt>引擎</dt><dd>Basalt / Strata / llama.cpp（MIT 协议）</dd>
<dt>数据</dt><dd>模型和对话都只保存在你的电脑上，不会上传</dd>
<dt>机器</dt><dd>9850X3D · RTX 5060 Ti 8G · 32G DDR5</dd>
<dt>快捷键</dt><dd><span class="kbd">Alt</span>+<span class="kbd">1</span>…<span class="kbd">0</span> 切页 · <span class="kbd">/</span> 搜模型 · <span class="kbd">Ctrl</span>+<span class="kbd">K</span> 去对话 · <span class="kbd">Esc</span> 回概览</dd>
</dl>
<div class="toolbar" style="margin-top:16px">
<button class="btn ghost" onclick="toast('检查更新','ModelHub 由 deploy.ps1 部署；更新 = 替换 webui/app.py 后重启计划任务。')">检查更新</button>
<button class="btn ghost" onclick="openDataDir()">打开数据目录</button>
</div>
</div>
</div>
</div></div></section>
</main></div>
<nav class="mobilenav" id="mobilenav"></nav>
<div class="toast" id="toast"></div>
<script>
const NAV=[['overview','概览','⌂'],['models','模型','▦'],['run','运行','▶'],['chat','对话','◍'],['agent','Agent','✦'],['schedule','定时','◷'],['image','画图','▧'],['video','视频','▣'],['monitor','监测','∿'],['downloads','下载','⇣'],['settings','设置','⚙']];
let models=[],running=null,lastModel=null,engines=[],hist=[],SETTINGS={},alertFired={};
let store=[],installed=[],imgModels=[],uncStore=[],mtab='rec',recTag='';
let sessions=[],cur=0,chatMode='chat',streaming=false;
let agentTasks=[],agentPerm='仅限工作区';
let dlJobs=[];
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
$('nav').innerHTML=NAV.map((n,i)=>`<button class="${i===0?'on':''}" onclick="go(${i})"><span class="ic">${n[2]}</span>${n[1]}</button>`).join('');
$('mobilenav').innerHTML=NAV.map((n,i)=>`<button class="${i===0?'on':''}" onclick="go(${i})">${n[1]}</button>`).join('');
function go(i){document.querySelectorAll('nav button').forEach((b,j)=>b.classList.toggle('on',j%NAV.length===i));
 document.querySelectorAll('.page').forEach(s=>s.classList.remove('on'));
 $('p-'+NAV[i][0]).classList.add('on');
 if(NAV[i][0]==='run')loadLogs(); if(NAV[i][0]==='schedule')loadSched();
 if(NAV[i][0]==='image'||NAV[i][0]==='video')probeComfy();
 if(NAV[i][0]==='models')loadStore();
 if(NAV[i][0]==='agent')loadAgent(); if(NAV[i][0]==='downloads')loadDownloads();}
function toast(title,sub){const t=$('toast');t.innerHTML=`<b>${esc(title)}</b><span>${sub?esc(sub):''}</span>`;
 t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',6000);}
const badge=t=>`<span class="badge ${t==='流畅'?'':t==='能跑'?'warn':'bad'}">${t}</span>`;
const engName=id=>(engines.find(e=>e.id===id)||{}).name||id;
function fitLabel(v){return v>=30?'流畅':v>=15?'能跑':v>=8?'勉强':'跑不动';}
function btn(m){
 if(running===m.id)return '<button class="btn stop" onclick="stop()">停止</button>';
 if(!m.startable)return '<button class="btn" disabled>不可启动</button>';
 if(!m.exists)return '<button class="btn" disabled>文件缺失</button>';
 if(running)return `<button class="btn" onclick="start('${m.id}',true)">切换启动</button>`;
 return `<button class="btn" onclick="start('${m.id}',false)">一键启动</button>`;}
function placeHtml(m){const p=m.placement;if(!p)return'';
 const cls=p.verdict==='可以跑'||p.verdict==='正在运行'?'ok':p.verdict==='内存吃紧'?'warn':'bad';
 const tot=p.vram_gib+p.ram_gib+p.disk_gib||1;
 return `<div class="minitier"><div class="v" style="flex:${p.vram_gib/tot}"></div><div class="r" style="flex:${p.ram_gib/tot}"></div><div class="d" style="flex:${p.disk_gib/tot}"></div></div>
 <div class="place ${cls}"><b>${p.verdict}</b> · 显卡约 ${p.vram_gib}G / 内存约 ${p.ram_gib}G${p.disk_gib?` / 硬盘兜底 ${p.disk_gib}G`:''}<br>${p.hint}</div>`;}
async function load(){
 let d;try{d=await(await fetch('/api/models')).json();}
 catch(e){const msg=`<div class="empty card">连不上 ModelHub 服务。<br>解决办法：确认计划任务 ModelHubWebUI 在跑，或手动启动后刷新本页。</div>`;
  $('rec').innerHTML=msg;$('instGrid').innerHTML=msg;return;}models=d.models;running=d.running;lastModel=d.last;
 engines=(await(await fetch('/api/engines')).json()).engines;
 $('spLast').textContent=lastModel||'—';
 $('runName').textContent=running||'无';
 const rm=models.find(m=>m.id===running);
 $('runEngine').textContent=rm?engName(rm.engine):'—';
 $('agentBackend').textContent=rm?rm.name:'本地模型未启动（Agent 会等模型，先启动一个）';
 $('step3').className='step '+(running?'done':'wait');
 $('step3p').textContent=running?('正在运行 '+running):'从下面的推荐里选一个';
 const rec=[...models].filter(m=>m.startable&&m.exists)
  .sort((a,b)=>((b.placement.verdict==='可以跑'||b.placement.verdict==='正在运行')-(a.placement.verdict==='可以跑'||a.placement.verdict==='正在运行'))
   ||(b.speed_num-a.speed_num)).slice(0,4);
 $('rec').innerHTML=rec.length?rec.map(m=>`<div class="rowline ${running===m.id?'run':''}"><div class="grow">
  <span class="mname">${esc(m.name)}</span>${m.uncensored?'<span class="tag unc">无审查</span>':''}<span class="tag">${esc(engName(m.engine))}</span>
  <div class="mnote">${esc(m.note)} · 首载${esc(m.first_load)}</div>
  <div class="mmeta"><span>实测速度<b>${esc(m.speed)}</b></span><span>上下文<b>${esc(m.ctx)}</b></span><span>大小<b>${esc(m.size)}</b></span><span>判定<b>${esc(m.placement.verdict)}</b></span></div>
 </div>${badge(m.tag)}${btn(m)}</div>`).join('')
  :`<div class="empty card">没有已就绪、可一键启动的模型。<br>解决办法：到「模型 → 已安装」看文件是否缺失，或在「推荐模型」下载一个。</div>`;
 const sel=rm||models.find(m=>m.id===lastModel);
 if(sel){const p=sel.placement,tot=p.vram_gib+p.ram_gib+p.disk_gib||1;
  $('tierV').style.flex=`0 0 ${Math.max(12,p.vram_gib/tot*100)}%`;
  $('tierR').style.flex=`0 0 ${p.ram_gib/tot*100}%`;
  $('tierCap').textContent=`${sel.name}：显卡约 ${p.vram_gib}G、内存约 ${p.ram_gib}G${p.disk_gib?`、硬盘兜底 ${p.disk_gib}G`:''}。越靠左越快。`;}}
function setMtab(t){mtab=t;
 document.querySelectorAll('#mTabs button').forEach(b=>b.classList.toggle('on',b.dataset.mt===t));
 ['rec','inst','unc','img','hf'].forEach(k=>$('mtab-'+k).style.display=k===t?'block':'none');
 if(t==='rec')loadStore(); if(t==='inst')loadInstalled(); if(t==='unc')loadUnc(); if(t==='img')loadImg();}
function setRecTag(t){recTag=t;
 document.querySelectorAll('#recChips .chip').forEach(c=>c.classList.toggle('on',c.dataset.tag===t));
 loadStore();}
async function loadStore(){
 const d=await(await fetch('/api/store')).json();store=d.store;
 const h=await(await fetch('/api/hw')).json();
 const vram=(h.vram_total||8192)/1024,ramFree=h.ram_free??32;
 const list=store.filter(m=>{
  if(recTag==='适合我的电脑'){return m.sizes[m.rec]*1.1<=ramFree||vram>=m.sizes[m.rec]*0.5;}
  if(recTag&&!recTag.includes('适合'))return m.tags.includes(recTag);
  return true;});
 $('recGrid').innerHTML=list.length?list.map(m=>{
  const sz=m.sizes[m.rec]||Object.values(m.sizes)[0];
  const verdict=sz*1.1<=ramFree?'能跑':(sz*1.6<=ramFree?'勉强':'跑不动');
  return `<div class="mcard">
  <div><span class="mname" style="font-size:15px">${esc(m.name)}</span>${m.tags.includes('看图')?'<span class="tag unc">看图</span>':''}</div>
  <div class="badge ${verdict==='能跑'?'':verdict==='勉强'?'warn':'bad'}">${verdict}</div>
  <div class="mnote">${esc(m.desc)}</div>
  <div class="mnote" style="font-size:12px;color:var(--ink3)">${esc(m.org)} · ${esc(m.released)}</div>
  <div class="mmeta"><span>下载<b>${sz} GB</b></span><span>量化<b>${esc(m.rec)}</b></span></div>
  <div style="display:flex;gap:8px;align-items:center">
  <select id="qsel-${esc(m.id)}" style="flex:1;padding:7px 10px">
   ${Object.keys(m.sizes).map(q=>`<option value="${esc(q)}"${q===m.rec?' selected':''}>${esc(q)}${q===m.rec?'（推荐）':''}</option>`).join('')}
  </select>
  <button class="btn" onclick="dlStore('${esc(m.id)}')">下载 ${sz} GB</button></div>
  </div>`;}).join('')
 :`<div class="empty card" style="grid-column:1/-1">这个分类下暂时没有适合的模型。<br>解决办法：点「全部」看看其他分类。</div>`;}

async function loadUnc(){
 const d=await(await fetch('/api/store')).json();uncStore=d.uncensored||[];
 $('uncGrid').innerHTML=uncStore.map(m=>{
  const sz=m.sizes[m.rec]||Object.values(m.sizes)[0];
  return `<div class="mcard">
  <div><span class="mname" style="font-size:15px">${esc(m.name)}</span><span class="tag unc">无审查</span>${m.gguf?'<span class="tag">GGUF</span>':'<span class="tag grey">原仓</span>'}</div>
  <div class="mnote">${esc(m.desc)}</div>
  <div class="mnote" style="font-size:12px;color:var(--ink3)">${esc(m.org)} · ${esc(m.repo)}</div>
  <div class="mmeta"><span>大小<b>${sz} GB</b></span><span>量化<b>${esc(m.rec)}</b></span></div>
  <div style="display:flex;gap:8px;align-items:center">
  <select id="qsel-${esc(m.id)}" style="flex:1;padding:7px 10px">
   ${Object.keys(m.sizes).map(q=>`<option value="${esc(q)}"${q===m.rec?' selected':''}>${esc(q)}${q===m.rec?'（推荐）':''}</option>`).join('')}
  </select>
  <button class="btn" onclick="dlStore('${esc(m.id)}')">下载</button></div></div>`;}).join('');}
async function dlStore(id){
 const m=store.find(x=>x.id===id)||uncStore.find(x=>x.id===id);if(!m)return;
 const q=$('qsel-'+id)?$('qsel-'+id).value:m.rec;
 const sz=m.sizes[q];
 if(!confirm(`下载 ${m.name}（${q}，约 ${sz} GB）？\n下载完成后自动登记到已安装。`))return;
 const r=await(await fetch('/api/dl/add',{method:'POST',body:JSON.stringify({kind:'download',
  name:`${m.name} ${q}`,size_gb:sz,repo:m.repo,quant:q,register:true,
  meta:{id:m.id,name:m.name,repo:m.repo,uncensored:!!m.uncensored}})})).json();
 toast(r.ok?'已开始下载 '+m.name:r.error,r.ok?'进度在「下载」页看，可暂停续传。':r.hint);
 if(r.ok)pollDl();}
async function loadInstalled(){
 const d=await(await fetch('/api/installed')).json();installed=d.items;
 $('instGrid').innerHTML=installed.length?installed.map(m=>{
  // 判定用后端按真实 vram_gib/ram_gib 算出的 placement，不按文件体积猜
  const p=m.placement,v=p?p.verdict:(m.exists?'文件就绪':'文件缺失');
  const vcls=running===m.id?'run':['可以跑','正在运行'].includes(v)?'':['勉强','内存吃紧'].includes(v)?'warn':'bad';
  const fit=p?`显卡约 ${p.vram_gib}G / 内存约 ${p.ram_gib}G`:'未登记，无法预估';
  return `<div class="mcard ${running===m.id?'run':''}">
  <div><span class="mname" style="font-size:15px">${esc(m.name)}</span>${m.uncensored?'<span class="tag unc">无审查</span>':''}${m.exists?'':'<span class="tag grey">文件缺失</span>'}${m.tag==='未登记'?'<span class="tag grey">未登记</span>':''}</div>
  <div><span class="badge ${vcls}">${esc(v)}</span> <span class="tag">${esc(m.engine)}</span> <span class="tag">${m.size_gib} GB</span></div>
  <div class="mnote">${esc(m.note||'')}</div>
  <div class="mnote">${esc(fit)} · 实测 <b>${esc(m.speed||'未测速')}</b></div>
  <div class="mnote" style="font-size:12px;color:var(--ink3);font-family:var(--mono)">${esc(m.path)}</div>
  <div style="display:flex;gap:8px;flex-wrap:wrap">
   ${m.startable?btn({id:m.id,startable:true,exists:m.exists}):''}
   <button class="btn ghost small" onclick="openLoc('${esc(m.path)}')">打开位置</button>
   <button class="btn stop small" onclick="delModel('${esc(m.id)}')">删除</button>
  </div></div>`;}).join('')
 :'<div class="empty card" style="grid-column:1/-1">还没有安装模型。<br>到「推荐模型」下载，或点上面「导入本地 GGUF」。</div>';}
async function loadImg(){
 const d=await(await fetch('/api/store')).json();imgModels=d.img;
 const probe=await(await fetch('/api/probe')).json();
 const comfy=!!(SETTINGS.engine_paths&&SETTINGS.engine_paths.comfyui);
 $('imgGrid').innerHTML=(probe.comfyui?'<div class="card" style="grid-column:1/-1;padding:16px 20px;margin:0"><b>ComfyUI 在线</b> <span class="cap">权重会直接下到它的 models 目录。</span></div>':'<div class="card" style="grid-column:1/-1;padding:16px 20px;margin:0"><b>还没探测到 ComfyUI</b> <span class="cap">先装 ComfyUI（默认 8188）并在 设置→推理引擎 填好路径；没装时权重会下到数据目录 comfyui-models/，之后手动放进 ComfyUI 的 models 文件夹。8G 显存选量化版（Z-Image Turbo / Wan2.2 480P）。</span></div>')
  +imgModels.map(m=>`<div class="mcard">
  <div><span class="mname" style="font-size:15px">${esc(m.name)}</span><span class="tag">${esc(m.kind)}</span></div>
  <div class="mnote">${esc(m.desc)}</div>
  <div class="mnote" style="font-size:12px;color:var(--ink3);font-family:var(--mono)">${esc(m.repo)}</div>
  <div id="imgfiles-${esc(m.id)}" class="mnote" style="font-family:var(--mono);font-size:12px"></div>
  <button class="btn ghost small" onclick="dlImg('${esc(m.id)}')">查看权重文件</button>
  </div>`).join('');}
async function dlImg(id){
 const m=imgModels.find(x=>x.id===id);if(!m)return;
 const box=$('imgfiles-'+id);box.textContent='正在读取仓库文件列表…';
 const r=await(await fetch('/api/imgdl/files',{method:'POST',body:JSON.stringify({repo:m.repo})})).json();
 if(!r.ok){box.textContent=r.error||'读取失败';toast(r.error||'读取失败',r.hint||'');return;}
 if(!r.files.length){box.textContent='仓库里没有权重文件（可能是 repackaged 格式或需要令牌）。';return;}
 box.innerHTML='权重文件（点一个下载）：<br>'+r.files.map(f=>`<a href="javascript:dlImgFile('${esc(m.repo)}','${esc(f)}','${esc(m.kind)}')" style="color:var(--blue)">${esc(f)}</a>`).join('<br>');}
async function dlImgFile(repo,file,kind){
 const r=await(await fetch('/api/imgdl',{method:'POST',body:JSON.stringify({repo,file,kind})})).json();
 if(r.ok){toast('已开始下载 '+file,r.comfy_installed?'下到 ComfyUI 的 models 目录。':'ComfyUI 没装：先下到数据目录 comfyui-models/，装好后移进去。');pollDl();}
 else toast(r.error||'下载失败',r.hint||'');}
function importDialog(){setMtab('inst');$('importPath').focus();}
async function importFile(){
 const p=$('importPath').value.trim();
 if(!p){toast('先选文件','点「选择文件…」或把 .gguf 路径粘贴进来。');return;}
 const r=await(await fetch('/api/import',{method:'POST',body:JSON.stringify({path:p})})).json();
 if(r.ok){toast('已导入 '+r.info.name,`量化 ${r.info.quant} · ${r.info.size_gib} GiB。到运行页选它启动。`);
  $('importPath').value='';loadInstalled();load();}
 else toast(r.error,r.hint);}
async function openLoc(p){const r=await(await fetch('/api/openloc',{method:'POST',body:JSON.stringify({path:p})})).json();
 if(!r.ok)toast(r.error,r.hint);}
async function delModel(id){const m=installed.find(x=>x.id===id);
 if(!confirm(`删除 ${m?m.name:id}？\n文件会一起删除（下载来的可重新下载）。`))return;
 const r=await(await fetch('/api/delmodel',{method:'POST',body:JSON.stringify({id})})).json();
 toast(r.ok?'已删除':r.error,r.hint||'');loadInstalled();load();}
async function hfSearch(){
 const q=$('hfq').value.trim();if(!q)return;
 $('hfResults').innerHTML='<div class="skel" style="min-height:80px"></div>';
 const r=await(await fetch('/api/hfsearch?q='+encodeURIComponent(q))).json();
 if(r.error){$('hfResults').innerHTML=`<div class="empty">${esc(r.error)}<br>${esc(r.hint||'')}</div>`;return;}
 if(!r.results.length){$('hfResults').innerHTML='<div class="empty">没找到。换个关键词，或确认仓库名（如 unsloth/Qwen3.6-35B-A3B-GGUF）。</div>';return;}
 $('hfResults').innerHTML=r.results.map(x=>`<div class="hfcard">
  <b>${esc(x.repo_id||x.name||'?')}</b> <span class="cap">下载 ${x.downloads??'?'} · 喜欢 ${x.likes??'?'}</span>
  ${x.files?`<div class="files">${x.files.slice(0,40).map(f=>`<a onclick="hfDl('${esc(x.repo_id)}','${esc(f)}')">${esc(f)}</a>`).join('<br>')}</div>`:''}
  <div class="toolbar" style="margin:8px 0 0">
   <button class="btn ghost small" onclick="dlRepo('${esc(x.repo_id)}')">下载整仓（GGUF）</button>
  </div></div>`).join('');}
async function hfDl(repo,file){
 const r=await(await fetch('/api/dl/add',{method:'POST',body:JSON.stringify({kind:'download',
  name:file,repo,quant:'',file,register:true,meta:{id:repo.replace(/\//g,'-'),name:file.replace('.gguf',''),repo,uncensored:false}})})).json();
 toast(r.ok?'已加入下载队列：'+file:r.error,r.hint||'');if(r.ok)pollDl();}
async function dlRepo(repo){
 const r=await(await fetch('/api/dl/add',{method:'POST',body:JSON.stringify({kind:'download',name:repo+'（GGUF 文件）',repo,quant:'',register:true,
  meta:{id:repo.replace(/\//g,'-'),name:repo,repo,uncensored:false}})})).json();
 toast(r.ok?'已加入下载队列：'+repo:r.error,r.hint||'');if(r.ok)pollDl();}
async function redetect(){
 $('recNote').textContent='正在重新检测硬件…';
 try{const d=await(await fetch('/api/recommend')).json();
  const top=d.ranked[0];
  $('recNote').textContent=top?`检测完成：现在最推荐 ${top.id}（${top.verdict}）。${top.reason}`
   :'检测完成：没有可启动的模型，检查模型文件是否还在。';
  await load();poll();
 }catch(e){$('recNote').textContent='检测失败：连不上 ModelHub 服务。确认 8901 在跑后刷新。';}}
async function start(id,sw,force){
 if(sw&&!confirm('切换会停掉当前模型、释放显存，Hermes 后端会短暂中断。继续？'))return;
 if(!force)toast('正在启动 '+id,'首载约 1–4 分钟，等 8080 就绪。');
 const r=await(await fetch('/api/start',{method:'POST',body:JSON.stringify({id,switch:sw,force:!!force})})).json();
 if(r.ok){toast('已启动 '+id,'等 8080 就绪后去对话页试一句。');load();return;}
 // 资源不够：不是硬拒绝——把判定和原因说清楚，让用户决定要不要仍然启动
 if(r.verdict&&!force){
  if(confirm(`${r.error}\n\n${r.hint}\n\n仍然启动吗？（引擎有弹性缓存，可能挤得进去；失败了会自动退出，不会损坏模型）`))
   return start(id,sw,true);
 }
 toast(r.error||'启动失败',r.hint||'');load();}
async function stop(){const r=await(await fetch('/api/stop',{method:'POST',body:'{}'})).json();
 toast(r.ok?'已停止，显存已释放':r.error,r.hint||'');load();}
/* 对话多会话 */
async function loadChats(){const d=await(await fetch('/api/chats')).json();
 sessions=d.sessions;if(!sessions.length)sessions=[{id:'s0',name:'会话 1',msgs:[]}];
 if(cur>=sessions.length)cur=0;renderSess();}
function renderSess(){$('sess').innerHTML=sessions.map((s,i)=>
 `<button class="${i===cur?'on':''}" onclick="cur=${i};renderSess()">${esc(s.name)}</button>`).join('')
 +'<button onclick="newSess()">＋ 新会话</button>';
 const sess=sessions[cur];
 // sessions 在 /api/chats 返回前是空数组；这里不兜底会抛异常，把同一行后面的 setInterval 全部掐掉
 const msgs=sess?sess.msgs:[];
 $('chatlog').innerHTML=msgs.length?msgs.map((m,i)=>msgHtml(m,i)).join('\n')
  :`<span class="sys">先在模型页启动一个模型，等 8080 就绪后发消息。</span>`;
 $('chatlog').scrollTop=1e9;}
function msgHtml(m,i){
 if(m.role==='user')return `<div class="msg user"><div class="mh">你
  <button onclick="editMsg(${i})">编辑</button><button onclick="delMsg(${i})">删除</button></div>${esc(m.content)}</div>`;
 return `<div class="msg assistant"><div class="mh">${esc(m.model||'模型')}
  <button onclick="regenMsg(${i})">重新生成</button><button onclick="editMsg(${i})">编辑</button><button onclick="delMsg(${i})">删除</button></div>${esc(m.content)}
  ${m.stat?`<div class="msgstat">${esc(m.stat)}</div>`:''}</div>`;}
async function newSess(){const r=await(await fetch('/api/chats',{method:'POST',body:JSON.stringify({op:'new'})})).json();
 sessions=r.sessions;cur=sessions.length-1;renderSess();}
async function delSess(){if(sessions.length===1){toast('只剩一个会话了','先新建一个再删，或用清空。');return;}
 if(!confirm('删除当前会话？'))return;
 const r=await(await fetch('/api/chats',{method:'POST',body:JSON.stringify({op:'delete',id:sessions[cur].id})})).json();
 sessions=r.sessions;cur=0;renderSess();}
async function clearChat(){if(!confirm('清空当前会话的全部消息？'))return;
 await fetch('/api/chats',{method:'POST',body:JSON.stringify({op:'clear',id:sessions[cur].id})});
 sessions[cur].msgs=[];renderSess();}
function editMsg(i){const m=sessions[cur].msgs[i];const v=prompt('编辑这条消息：',m.content);
 if(v==null)return;fetch('/api/chats/edit',{method:'POST',body:JSON.stringify({id:sessions[cur].id,idx:i,content:v})}).then(()=>loadChats());}
function delMsg(i){if(!confirm('删除这条消息？'))return;
 fetch('/api/chats/del',{method:'POST',body:JSON.stringify({id:sessions[cur].id,idx:i})}).then(()=>loadChats());}
function regenMsg(i){if(!confirm('重新生成这条回答？会删掉它和前面的提问。'))return;
 fetch('/api/chats/regen',{method:'POST',body:JSON.stringify({id:sessions[cur].id,idx:i})}).then(r=>r.json()).then(r=>{
  sessions[cur].msgs=r.context;renderSess();send();});}
async function saveSysPrompt(){const r=await(await fetch('/api/settings',{method:'POST',
 body:JSON.stringify({system_prompt:$('sysPrompt').value})})).json();
 toast(r.ok?'系统提示词已保存':r.error,r.ok?'下一轮对话生效。':r.hint);if(r.ok)SETTINGS=r.settings;}
function setChatMode(m){chatMode=m;
 document.querySelectorAll('#chatModes button').forEach(b=>b.classList.toggle('on',b.dataset.mode===m));
 $('msg').placeholder=m==='chat'?'输入消息，回车发送（Shift+回车换行）':
  m==='image'?'画图模式：描述画面就能画，可以说「竖屏」「画 4 张」；附上图片说「把背景换成海边」就能改图':
  '视频模式：描述画面就能生成视频，可以说「竖屏」「5 秒」；附上图片能让它动起来';}
function chatKey(e){if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send();}}
function exportChat(){const s=sessions[cur];
 const md='# '+s.name+'\n\n'+s.msgs.map(m=>'## '+(m.role==='user'?'你':(m.model||'模型'))+'\n\n'+m.content).join('\n\n')+'\n';
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([md],{type:'text/markdown'}));
 a.download='modelhub-'+s.name+'.md';a.click();URL.revokeObjectURL(a.href);
 toast('已导出','Markdown 文件已下载。');}
async function send(){const i=$('msg'),v=i.value.trim();if(!v||streaming)return;
 const btnEl=i.nextElementSibling;
 if(chatMode!=='chat'){toast('画图/视频模式','本地画图/视频走 ComfyUI；在 设置→高级 或运行页接入对应工作流后可在这里直接出图。');return;}
 i.value='';streaming=true;btnEl.disabled=true;btnEl.textContent='生成中…';
 const msgs=sessions[cur].msgs.map(m=>({role:m.role,content:m.content}));
 const myIdx=sessions[cur].msgs.length;
 await fetch('/api/chats/append',{method:'POST',body:JSON.stringify({id:sessions[cur].id,
  msg:{role:'user',content:v}})});
 await loadChats();
 const t0=performance.now();
 const es=new EventSource('/api/chatstream?id='+encodeURIComponent(sessions[cur].id)+'&idx='+myIdx+'&msgs='+encodeURIComponent(JSON.stringify(msgs)));
 es.onmessage=ev=>{const d=JSON.parse(ev.data);
  if(d.type==='token'){$('chatlog').insertAdjacentHTML('beforeend',`<div class="msg assistant" id="streaming"><div class="mh">模型…</div>${esc(d.text)}</div>`);$('chatlog').scrollTop=1e9;}
  else if(d.type==='done'){es.close();streaming=false;btnEl.disabled=false;btnEl.textContent='发送';
   const secs=((performance.now()-t0)/1000).toFixed(1);
   const stat=`${d.usage?.completion_tokens??'?'} tokens · ${secs} 秒${d.tok_s?' · '+d.tok_s+' tok/s':''}`;
   fetch('/api/chats/append',{method:'POST',body:JSON.stringify({id:sessions[cur].id,
    msg:{role:'assistant',content:d.reply,model:d.model,stat}})}).then(()=>loadChats());}
  else if(d.type==='error'){es.close();streaming=false;btnEl.disabled=false;btnEl.textContent='发送';
   toast(d.error,d.hint);loadChats();}};
 es.onerror=()=>{es.close();streaming=false;btnEl.disabled=false;btnEl.textContent='发送';
  toast('连接断了','模型可能还在加载。看运行页日志确认 8080 在线后重试。');loadChats();};}
/* 运行页 */
async function loadLogs(){const r=await(await fetch('/api/logs')).json();
 $('logTail').textContent=r.log||'暂无日志（模型还没启动过）';$('logTail').scrollTop=1e9;}
async function loadSettings(){const s=await(await fetch('/api/settings')).json();SETTINGS=s;
 $('setCtx').value=s.ctx;$('setTemp').value=s.temperature;$('setMax').value=s.max_tokens;syncOut();
 $('setTheme').value=s.theme||'light';applyTheme(s.theme||'light');
 $('setFont').value=s.font_scale||1;applyFont(s.font_scale||1);
 $('setScroll').value=s.chat_scroll||'bottom';$('setLang').value=s.lang||'auto';
 $('setAutostart').checked=!!s.autostart;$('setTray').checked=!!s.minimize_tray;
 $('setClose').value=s.close_action||'exit';
 $('setModelDir').value=s.model_dir||'';$('setArtDir').value=s.art_dir||'';
 $('setCtxNum').value=s.ctx;$('setTempNum').value=s.temperature;$('setMaxNum').value=s.max_tokens;
 $('setApiPort').value=s.api_port;$('setGwPort').value=s.gateway_port;
 $('setCpuEngine').checked=!!s.cpu_engine;$('setAccel').value=s.accel||'auto';
 $('setHfMirror').value=s.hf_mirror||'';$('setHfToken').value=s.hf_token||'';$('setGhPrefix').value=s.github_prefix||'';
 $('setRestart').checked=!!s.restart_on_crash;$('setFlash').checked=!!s.flash_attn;
 $('setSpec').checked=!!s.spec_decode;$('setLan').checked=!!s.api_lan;
 $('sysPrompt').value=s.system_prompt||'';
 $('agentWorkInput').value=s.work_dir||'';
 const a=s.alerts||{};$('alVram').value=a.vram_pct;$('alRam').value=a.ram_free_gib;
 $('alTemp').value=a.temp_c;$('alUtil').value=a.gpu_util_pct;
 $('engineList').innerHTML=(engines.length?engines:[]).map(e=>`<div class="rowline"><div class="grow">
  <span class="mname" style="font-size:15px">${esc(e.name)}</span><span class="tag">${e.kind==='local'?'本地':e.kind==='remote'?'远程':'外接'}</span>
  <div class="mnote">${esc(e.desc)}</div><div class="mnote" style="font-family:var(--mono);font-size:12px">${esc(e.path||'')}</div></div>
  <span class="badge ${e.online?'':'warn'}">${e.online?'在线':'未运行'}</span></div>`).join('')
  ||'<div class="empty">引擎注册表为空，检查 engines.json。</div>';
 renderTp();renderSkills();loadPush();
 renderRunSettings();
 markPreset(s.preset);}
function renderRunSettings(){
 const rs=SETTINGS.run?.[running]||{};
 const th=rs.thinking||SETTINGS.thinking||'默认';
 document.querySelectorAll('#thinkRadio .radio').forEach(r=>{const on=r.dataset.th===th;
  r.classList.toggle('on',on);r.querySelector('input').checked=on;});
 const nm=rs.nommap||SETTINGS.nommap||'auto';
 document.querySelectorAll('#nommapRadio .radio').forEach(r=>{const on=r.dataset.nm===nm;
  r.classList.toggle('on',on);r.querySelector('input').checked=on;});
 document.querySelectorAll('#thinkRadio input,#nommapRadio input').forEach(r=>
  r.onchange=()=>{const p=r.closest('.radio');
   (r.name==='th'?document.querySelectorAll('#thinkRadio .radio'):document.querySelectorAll('#nommapRadio .radio')).forEach(x=>x.classList.toggle('on',x===p));});}
function syncOut(){$('outCtx').textContent=(+$('setCtx').value/1024)+'K';
 $('outTemp').textContent=$('setTemp').value;$('outMax').textContent=$('setMax').value;
 $('presetNote').textContent='改动滑杆后保存即为自定义档；预设：快 32K / 长 128K / 极限 24万。';}
['setCtx','setTemp','setMax'].forEach(id=>$(id).addEventListener('input',syncOut));
function markPreset(p){document.querySelectorAll('#presets .chip').forEach(c=>
 c.classList.toggle('on',c.dataset.preset===p));}
async function applyPreset(p){const r=await(await fetch('/api/settings',{method:'POST',
 body:JSON.stringify({preset:p})})).json();
 if(!r.ok){toast(r.error,r.hint);return;}
 toast('已切到「'+({fast:'快',long:'长',extreme:'极限'}[p])+'」档','下次启动模型生效。');loadSettings();}
async function saveSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 ctx:+$('setCtx').value,temperature:+$('setTemp').value,max_tokens:+$('setMax').value})})).json();
 if(r.ok){toast('参数已保存','下次启动模型时生效。');loadSettings();}
 else toast(r.error,r.hint);}
async function saveAllSettings(){
 const paths={};document.querySelectorAll('[data-engine]').forEach(i=>paths[i.dataset.engine]=i.value);
 const body={theme:$('setTheme').value,font_scale:+$('setFont').value,
  autostart:$('setAutostart').checked,api_port:+$('setApiPort').value,
  gateway_port:+$('setGwPort').value,model_dir:$('setModelDir').value,
  ctx:+$('setCtxNum').value,temperature:+$('setTempNum').value,
  max_tokens:+$('setMaxNum').value,engine_paths:paths};
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify(body)})).json();
 if(r.ok){toast('设置已保存',r.note||'API 端口等改动下次启动模型生效。');loadSettings();}
 else toast(r.error,r.hint);}
async function saveAlerts(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 alerts:{vram_pct:+$('alVram').value,ram_free_gib:+$('alRam').value,
         temp_c:+$('alTemp').value,gpu_util_pct:+$('alUtil').value}})})).json();
 if(r.ok){toast('告警阈值已保存','超过阈值监测页会红条提醒。');SETTINGS=r.settings;alertFired={};}
 else toast(r.error,r.hint);}
function setCat(c){document.querySelectorAll('#setCat button').forEach(b=>b.classList.toggle('on',b.dataset.cat===c));
 ['general','gpu','engine','member','api','adv','about'].forEach(k=>$('cat-'+k).style.display=k===c?'block':'none');}
async function saveGpuSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 model_dir:$('setModelDir').value,art_dir:$('setArtDir').value,accel:$('setAccel').value,
 ctx:+$('setCtxNum').value,temperature:+$('setTempNum').value,max_tokens:+$('setMaxNum').value})})).json();
 toast(r.ok?'已保存':r.error,r.ok?'显卡检测会自动更新。':r.hint);if(r.ok)loadSettings();}
async function saveEngineSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 api_port:+$('setApiPort').value,cpu_engine:$('setCpuEngine').checked})})).json();
 toast(r.ok?'已保存':r.error,r.ok?'API 端口下次启动模型生效。':r.hint);if(r.ok)loadSettings();}
async function saveMemberSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 hf_mirror:$('setHfMirror').value,hf_token:$('setHfToken').value,github_prefix:$('setGhPrefix').value})})).json();
 toast(r.ok?'已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function saveAdvSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 gateway_port:+$('setGwPort').value})})).json();
 toast(r.ok?'已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function saveRunSettings(){
 const th=document.querySelector('#thinkRadio input:checked')?.value||'默认';
 const nm=document.querySelector('#nommapRadio input:checked')?.value||'auto';
 const r=await(await fetch('/api/runsettings',{method:'POST',body:JSON.stringify({
  model:running||'',thinking:th,nommap:nm,
  restart_on_crash:$('setRestart').checked,flash_attn:$('setFlash').checked,
  spec_decode:$('setSpec').checked,api_lan:$('setLan').checked})})).json();
 toast(r.ok?'运行参数已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function restoreRunDefaults(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 thinking:'默认',nommap:'auto',restart_on_crash:false,flash_attn:true,spec_decode:true,api_lan:false})})).json();
 toast(r.ok?'已恢复默认':r.error,r.hint||'');if(r.ok)loadSettings();}
/* 第三方 API */
function renderTp(){const tp=SETTINGS.third_party||[];
 $('tpList').innerHTML=tp.length?tp.map((t,i)=>`<div class="rowline"><div class="grow">
  <span class="mname" style="font-size:15px">${esc(t.name)}</span>
  <div class="mnote">${esc(t.model||'未填模型名')} · ${esc(t.base_url||'未填地址')}</div>
  <div class="mnote" style="font-family:var(--mono);font-size:12px">Key ${t.key?'已填（'+esc(t.key.slice(0,6))+'…）':'未填'}</div></div>
  <button class="btn stop small" onclick="tpDel(${i})">删除</button></div>`).join('')
 :'<div class="empty">还没有添加。本地模型显存不够、或者要跑 Agent 长任务时，可以接入 Claude、DeepSeek、通义千问、Kimi、智谱等大模型 API。</div>';}
function tpAdd(){const name=prompt('API 名称，如 DeepSeek：');if(!name)return;
 const base=prompt('Base URL，如 https://api.deepseek.com：','https://api.deepseek.com');
 const model=prompt('模型名，如 deepseek-chat：','deepseek-chat');
 const key=prompt('Key（只保存在这台电脑上）：');
 SETTINGS.third_party=SETTINGS.third_party||[];
 SETTINGS.third_party.push({id:'tp'+Date.now(),name,base_url:base,model,key});
 renderTp();toast('已添加（未保存）','点「保存」写入设置。');}
async function tpDel(i){SETTINGS.third_party.splice(i,1);renderTp();
 await fetch('/api/settings',{method:'POST',body:JSON.stringify({third_party:SETTINGS.third_party})});toast('已删除','');}
async function saveTp(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({third_party:SETTINGS.third_party||[]})})).json();
 toast(r.ok?'第三方 API 已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
/* 技能 */
function renderSkills(){const sk=SETTINGS.skills||[];
 $('skillList').innerHTML=sk.length?sk.map((s,i)=>`<div class="rowline"><div class="grow">
  <span class="mname" style="font-size:15px">${esc(s.name)}</span>
  <div class="mnote">${esc((s.content||'').slice(0,80))}${(s.content||'').length>80?'…':''}</div></div>
  <button class="btn stop small" onclick="delSkill(${i})">删除</button></div>`).join('')
 :'<div class="empty">还没有技能。添加后会随 Agent 任务一起发给模型。</div>';}
async function addSkill(){const name=$('skillName').value.trim(),content=$('skillContent').value.trim();
 if(!name||!content){toast('先填技能名和内容','比如：代码风格 / 回答代码时优先用 Python 3.12。');return;}
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({skills:[...(SETTINGS.skills||[]),{id:'sk'+Date.now(),name,content}]})})).json();
 toast(r.ok?'技能已添加':r.error,r.hint||'');if(r.ok){$('skillName').value='';$('skillContent').value='';loadSettings();}}
async function delSkill(i){const sk=[...(SETTINGS.skills||[])];sk.splice(i,1);
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({skills:sk})})).json();
 toast(r.ok?'已删除':r.error,r.hint||'');if(r.ok)loadSettings();}
/* 推送渠道 */
const PUSH_CH=[['telegram','Telegram',['telegram_token','telegram_chat']],['feishu','飞书',['feishu_webhook']],
 ['dingtalk','钉钉',['dingtalk_webhook']],['ntfy','ntfy',['ntfy_topic']],['wechat','微信',['wechat_url']],['qq','QQ',['qq_url']]];
const PUSH_LABEL={telegram_token:'Bot Token',telegram_chat:'聊天 ID',feishu_webhook:'Webhook',dingtalk_webhook:'Webhook',ntfy_topic:'话题名',wechat_url:'推送 URL',qq_url:'推送 URL'};
function loadPush(){const p=SETTINGS.push||{};
 $('pushForms').innerHTML=PUSH_CH.map(([id,name,fields])=>`<div class="formrow"><label>${name}</label>
  ${fields.map(f=>`<input type="text" data-push="${f}" placeholder="${PUSH_LABEL[f]||f}" value="${esc(p[f]||'')}" style="flex:1">`).join('')}</div>`).join('');}
async function savePush(){const p={};document.querySelectorAll('[data-push]').forEach(i=>p[i.dataset.push]=i.value);
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({push:p})})).json();
 toast(r.ok?'推送配置已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function testPush(){const ch=prompt('测试哪个渠道？telegram / feishu / dingtalk / ntfy / wechat / qq','telegram');
 const r=await(await fetch('/api/pushtest',{method:'POST',body:JSON.stringify({channel:ch||'telegram'})})).json();
 toast(r.ok?'测试消息已发送':r.error,r.hint||'');}
/* 定时 */
async function loadSched(){const d=await(await fetch('/api/schedules')).json();
 $('schBody').innerHTML=d.items.length?d.items.map((s,i)=>
  `<tr><td>${esc(s.when)}</td><td>${esc(s.what)}</td><td><button class="btn ghost" onclick="delSched(${i})">删除</button></td></tr>`).join('')
  :'<tr><td colspan="3" class="empty">还没有定时任务</td></tr>';}
function exampleSched(when,what){$('schWhen').value=when;$('schWhat').value=what;}
async function addSched(){const when=$('schWhen').value.trim(),what=$('schWhat').value.trim();
 if(!when||!what){toast('先填时间和任务','比如：每天 09:00 / 汇总昨天的日志');return;}
 await fetch('/api/schedules',{method:'POST',body:JSON.stringify({when,what})});
 $('schWhen').value='';$('schWhat').value='';loadSched();}
async function delSched(i){await fetch('/api/schedules',{method:'POST',body:JSON.stringify({delete:i})});loadSched();}
/* Agent */
function loadAgent(){const d=agentTasks;
 $('agentWork').textContent=SETTINGS.work_dir||'还没有选择';
 $('agentPerm').textContent=agentPerm;
 $('agentTasks').innerHTML=d.length?d.map(t=>`<div class="rowline"><div class="grow">
  <span class="mname" style="font-size:14px">${esc(t.title)}</span>
  <span class="tag ${t.status==='done'?'':'warn'}">${esc(t.status)}</span></div>
  <button class="btn stop small" onclick="agentDel('${esc(t.id)}')">删除</button></div>`).join('')
 :'<div class="empty">还没有任务。描述一个任务交给 Agent。</div>';
 $('agentLog').innerHTML=d.length?d.map(t=>`<div style="margin-bottom:14px"><b>${esc(t.title)}</b>（${esc(t.status)}）\n${t.msgs.map(m=>(m.role==='user'?'你：':'模型：')+m.content).join('\n\n')}</div>`).join('\n')
 :'<div class="empty">还没有任务</div>';}
function agentPermCycle(){agentPerm=agentPerm==='仅限工作区'?'可执行命令':'仅限工作区';
 $('agentPerm').textContent=agentPerm;toast('权限已切换','仅限工作区：只读写文件；可执行命令：模型可跑命令。');}
async function agentNew(){const title=prompt('任务标题：','整理工作文件夹');if(!title)return;
 const r=await(await fetch('/api/agent',{method:'POST',body:JSON.stringify({op:'new',title})})).json();
 agentTasks=r.tasks;loadAgent();}
async function agentDel(id){const r=await(await fetch('/api/agent',{method:'POST',body:JSON.stringify({op:'delete',id})})).json();
 agentTasks=r.tasks;loadAgent();}
async function saveAgentWork(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({work_dir:$('agentWorkInput').value})})).json();
 toast(r.ok?'工作文件夹已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function agentSend(){const v=$('agentInput').value.trim();if(!v)return;
 $('agentInput').value='';
 if(!SETTINGS.work_dir){toast('先设置工作文件夹','Agent 只在工作文件夹里干活。');return;}
 if(!running){toast('模型还没启动','先在运行页启动一个模型（建议 27B 以上），再回来发任务。');return;}
 const r=await(await fetch('/api/agent',{method:'POST',body:JSON.stringify({op:'new',title:v.slice(0,60)})})).json();
 agentTasks=r.tasks;const tid=agentTasks[agentTasks.length-1].id;loadAgent();
 toast('任务已提交','模型正在处理…');
 const rr=await(await fetch('/api/agent/run',{method:'POST',body:JSON.stringify({id:tid,task:v})})).json();
 if(rr.ok){toast('任务完成',`模型回复已记录（${rr.seconds||'?'}s）。`);}else toast(rr.error,rr.hint||'');
 const r2=await(await fetch('/api/agent',{method:'POST',body:JSON.stringify({op:'status',id:tid,status:rr.ok?'done':'error'})})).json();
 agentTasks=r2.tasks;loadAgent();}
/* ComfyUI */
async function probeComfy(){const d=await(await fetch('/api/probe')).json();
 const html=d.comfyui?`<b>ComfyUI 在线</b><p class="lede" style="margin:8px 0">打开 <a href="http://127.0.0.1:8188" target="_blank">127.0.0.1:8188</a> 用工作流画图/生成视频。注意：画图和大模型抢显存，跑之前先停本地模型。</p>`
 :`<b>还没探测到 ComfyUI</b><p class="lede" style="margin:8px 0">解决办法：装 ComfyUI 后启动它（默认 8188 端口），刷新本页就会自动连上。8G 显存选量化版模型（Z-Image Turbo / Wan2.2 480P），跑之前先停本地大模型释放显存。</p>`;
 $('comfyCard').innerHTML=html;$('comfyCard2').innerHTML=html;}
/* 下载任务 */
async function pollDl(){try{const d=await(await fetch('/api/dl')).json();dlJobs=d.jobs;}catch(e){return;}
 renderDl();}
function renderDl(){renderDlList();if(!dlJobs.length){const b=$('dlBox');if(b)b.innerHTML='';return;}
 let box=$('dlBox');
 if(!box){box=document.createElement('div');box.id='dlBox';
  box.style.cssText='position:fixed;left:224px;bottom:24px;max-width:420px;z-index:9';
  document.body.appendChild(box);}
 box.innerHTML=dlJobs.filter(j=>['running','paused'].includes(j.status)).map(j=>{
  const pct=j.total?Math.min(100,Math.round(j.done/j.total*100)):0;
  const gb=x=>(x/2**30).toFixed(1);
  return `<div class="jobrow" style="margin-bottom:8px"><div class="grow">
   <b>${esc(j.name)}</b>
   <span>${j.status==='running'?(j.total?`${gb(j.done)} / ${gb(j.total)} GB · ${pct}%`:'下载中…'):'失败'}</span>
   <div class="prog"><i style="width:${pct}%"></i></div></div>
   ${j.error?`<div class="joberr">${esc(j.error)}</div>`:''}
   ${j.status==='error'?`<button class="btn ghost mini" onclick="dlRetry('${esc(j.id)}')">重试</button>`:`<button class="btn ghost mini" onclick="dlCancel('${esc(j.id)}')">取消</button>`}</div>`;}).join('')
  +`<div style="font-size:11.5px;color:var(--ink3);margin-top:4px">下载任务 · <a href="javascript:dlClearDone()" style="color:var(--blue)">清除已完成</a></div>`;}

async function loadDownloads(){
 const s=await(await fetch('/api/settings')).json();SETTINGS=s;
 const d=s.downloads||{};
 $('dlMirror').value=d.mirror||'hf-mirror';
 $('dlProxy').value=d.proxy||'';
 $('dlThreads').value=String(d.threads||8);
 $('dlProxyList').innerHTML='<option value="">（选择已存代理）</option>'+(d.proxies||[]).map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('')
  +'<option value="http://127.0.0.1:7890">http://127.0.0.1:7890（N100 mihomo）</option>';
 pollDl();}
async function saveDlSettings(){
 const proxies=[...new Set([$('dlProxy').value.trim(),...((SETTINGS.downloads||{}).proxies||[])].filter(Boolean))];
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({downloads:{
  mirror:$('dlMirror').value,proxy:$('dlProxy').value.trim(),proxies,threads:parseInt($('dlThreads').value)}})})).json();
 $('dlSetNote').textContent=r.ok?'已保存，新下载任务生效。':'保存失败';
 if(r.ok){SETTINGS=r.settings;loadDownloads();}}
async function addProxy(){
 const v=$('dlProxy').value.trim();
 if(!v){toast('先填代理地址','如 http://127.0.0.1:7890');return;}
 const proxies=[...new Set([v,...((SETTINGS.downloads||{}).proxies||[])])];
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({downloads:{proxy:v,proxies}})})).json();
 toast(r.ok?'代理已添加并启用':'添加失败',v);if(r.ok)loadDownloads();}
async function testProxy(){
 $('dlSetNote').textContent='测试中…';
 const r=await(await fetch('/api/dl/proxy_test',{method:'POST',body:JSON.stringify({
  proxy:$('dlProxy').value.trim(),mirror:$('dlMirror').value})})).json();
 $('dlSetNote').textContent=r.ok?`连接正常：${r.base} 经 ${r.proxy}，${r.ms} ms`:(r.error+' '+(r.hint||''));}
async function dlPause(id){await fetch('/api/dl/pause',{method:'POST',body:JSON.stringify({id})});pollDl();}
function fmtSpeed(x){if(!x)return'—';return x>=1048576?(x/1048576).toFixed(1)+' MB/s':Math.round(x/1024)+' KB/s';}
function renderDlList(){
 const box=$('dlList');if(!box)return;
 if(!dlJobs.length){box.innerHTML='<div class="empty">暂无下载任务。</div>';return;}
 const gb=x=>((x||0)/2**30).toFixed(2);
 box.innerHTML=dlJobs.slice().reverse().map(j=>{
  const pct=j.total?Math.min(100,Math.round((j.done||0)/j.total*100)):0;
  const eta=(j.status==='running'&&j.speed&&j.total)?Math.round((j.total-j.done)/j.speed/60)+' 分钟':'';
  const st={running:'下载中',paused:'已暂停',done:'已完成',error:'失败',cancelled:'已取消'}[j.status]||j.status;
  return `<div class="jobrow" style="margin-bottom:10px"><div class="grow">
   <b>${esc(j.name)}</b> <span class="tag">${st}</span>
   <span>${gb(j.done)} / ${gb(j.total)} GB · ${pct}% · ${fmtSpeed(j.speed)}${eta?' · 剩余约 '+eta:''}</span>
   <div class="prog"><i style="width:${pct}%"></i></div>
   ${j.error?`<div class="joberr">${esc(j.error)}</div>`:''}</div>
   ${j.status==='running'?`<button class="btn ghost mini" onclick="dlPause('${esc(j.id)}')">暂停</button>
   <button class="btn ghost mini" onclick="dlCancel('${esc(j.id)}')">取消</button>`:''}
   ${['paused','error','cancelled'].includes(j.status)?`<button class="btn mini" onclick="dlRetry('${esc(j.id)}')">${j.status==='paused'?'继续':'重试续传'}</button>`:''}
  </div>`;}).join('');}
async function dlCancel(id){await fetch('/api/dl/cancel',{method:'POST',body:JSON.stringify({id})});pollDl();}
async function dlRetry(id){await fetch('/api/dl/retry',{method:'POST',body:JSON.stringify({id})});pollDl();}
async function dlClearDone(){await fetch('/api/dl/clear',{method:'POST',body:'{}'});pollDl();}
/* 监测 */
function checkAlerts(h){const a=SETTINGS.alerts;if(!a)return;
 const vramPct=h.vram_total?h.vram_used/h.vram_total*100:null;
 const hits=[];
 if(vramPct!=null&&vramPct>=a.vram_pct)hits.push(['vram',`显存占用 ${vramPct.toFixed(0)}% ≥ ${a.vram_pct}%：先停模型或关占显存的程序。`]);
 if(h.ram_free!=null&&h.ram_free<a.ram_free_gib)hits.push(['ram',`空闲内存 ${h.ram_free} GiB < ${a.ram_free_gib} GiB：关浏览器/大程序，或换 Compact 这类轻模型。`]);
 if(h.temp!=null&&h.temp>=a.temp_c)hits.push(['temp',`GPU 温度 ${h.temp}°C ≥ ${a.temp_c}°C：检查散热，必要时停模型降温。`]);
 if(h.gpu_util!=null&&h.gpu_util>=a.gpu_util_pct)hits.push(['util',`GPU 利用率 ${h.gpu_util}% ≥ ${a.gpu_util_pct}%：有程序在抢显卡（打游戏时别跑模型）。`]);
 const box=$('alertBox');
 box.className='alertbox'+(hits.length?' on':'');
 box.innerHTML=hits.map(x=>'⚠ '+esc(x[1])).join('<br>');
 hits.forEach(([k,msg])=>{if(!alertFired[k]){alertFired[k]=1;toast('硬件告警',msg);}});
 Object.keys(alertFired).forEach(k=>{if(!hits.some(x=>x[0]===k))delete alertFired[k];});}
function drawChart(){const c=$('chart'),x=c.getContext('2d');x.clearRect(0,0,c.width,c.height);
 if(hist.length<2)return;
 const line=(key,color)=>{x.strokeStyle=color;x.lineWidth=2;x.beginPath();
  hist.forEach((h,i)=>{const px=i/(Math.max(hist.length,60)-1)*c.width,py=c.height-8-(h[key]||0)/100*(c.height-16);
   i?x.lineTo(px,py):x.moveTo(px,py);});x.stroke();};
 line('util','#bf5a36');line('vramPct','#3e6288');}
async function pollProc(){try{const d=await(await fetch('/api/modelproc')).json();
 const p=d.proc;
 if(p){const f=p.file_gib?`，权重文件 ${p.file_gib} GiB 走 mmap（按需进内存，不计入 RSS）`:'';
  $('procInfo').textContent=`${p.name}（PID ${p.pid}）：常驻内存 ${p.rss_gib} GiB，CPU ${p.cpu_pct}%${p.children?'，'+p.children+' 个子进程':''}${f}`;}
 else $('procInfo').textContent='现在没有运行模型。启动对话模型后，这里会显示它占用的资源。';}catch(e){}}
async function poll(){
 // 端口状态与硬件分开取：硬件接口慢或失败时，8080/3425 的状态不能跟着一起哑掉
 let s=null;try{s=await(await fetch('/api/status')).json();}catch(e){}
 if(s){
  $('d3425').className='dot'+(s.p3425?' on':'');$('s3425').textContent=s.p3425?'在线':'离线';
  $('d8080').className='dot'+(s.p8080?' on':'');$('s8080').textContent=s.p8080?'就绪':(s.running?'加载中':'未启动');
  $('run8080').textContent=s.p8080?'就绪':(s.running?'加载中，首载约 1–4 分钟':'未启动');
  $('run3425').textContent=s.p3425?'在线（勿停）':'离线 —— Hermes 网关没跑，飞书助手会哑';
  // 外部启动（跑 bat / 别的工具起的模型）也能在运行页显示并停止
  if(s.external&&!s.running){
   const em=models.find(m=>m.id===s.external.id);
   $('runName').textContent=em?em.name:(s.external.model||'外部模型');
   $('runSrc').textContent='外部启动（非 ModelHub）';
   $('runEngine').textContent=em?engName(em.engine):'—';
  } else if(s.running){
   $('runSrc').textContent='ModelHub 启动';
  } else if(s.p8080){
   $('runName').textContent='外部模型（清单未返回）';$('runSrc').textContent='外部启动（非 ModelHub）';$('runEngine').textContent='—';
  } else {
   $('runName').textContent='无';$('runSrc').textContent='—';
  }
  if(s.running!==running)load();}
 try{
 const h=await(await fetch('/api/hw')).json();
 $('gpu').textContent=h.gpu||'—';
 $('gpuSub').textContent=h.gpu_util!=null?`利用率 ${h.gpu_util}%`:'—';
 $('gpuBar').style.width=(h.gpu_util||0)+'%';
 $('gpuTemp').textContent=h.temp!=null?`温度 ${h.temp}°C`+(h.power!=null?` · 功耗 ${h.power}/${h.power_max} W`:''):'';
 $('vram').textContent=h.vram_used!=null?`${h.vram_used} / ${h.vram_total}`:'—';
 $('vramBar').style.width=h.vram_total?(h.vram_used/h.vram_total*100)+'%':'0';
 $('ram').textContent=h.ram_free!=null?`${h.ram_free} GiB 空闲`:'—';
 $('ramSub').textContent=h.ram_total?`共 ${h.ram_total} GiB${h.ram_used!=null?`，已用 ${h.ram_used}`:''}`:'';
 $('ramBar').style.width=h.ram_total?((h.ram_total-h.ram_free)/h.ram_total*100)+'%':'0';
 $('cpu').textContent=h.cpu_pct!=null?h.cpu_pct+'%':'—';
 $('cpuSub').textContent=h.cpu_name||'';
 $('temp').textContent=h.temp!=null?h.temp:'—';$('disk').textContent=h.d_free??'—';
 if(h.gpu)$('spGpu').textContent=h.gpu;
 if(h.vram_total)$('spVram').textContent=`${(h.vram_total/1024).toFixed(0)} GB 显存，已用 ${(h.vram_used/1024).toFixed(1)} GB`;
 if(h.ram_total){$('spRam').textContent=h.ram_total+' GB DDR5';$('spRamFree').textContent='可用 '+h.ram_free+' GB';}
 if(h.d_free!=null)$('spDisk').textContent='剩余 '+h.d_free+' GiB，固态';
 const gd=$('gpuDetect');
 if(gd){gd.textContent=h.gpu?`检测到：${h.gpu}（${(h.vram_total/1024).toFixed(1)} GB）· 推理用 ${SETTINGS.accel==='auto'?'CUDA（N 卡）':SETTINGS.accel}`:'没检测到 NVIDIA 显卡。可在「模型与显卡」手动指定加速方式。';}
 checkAlerts(h);
 hist.push({util:h.gpu_util||0,vramPct:h.vram_total?h.vram_used/h.vram_total*100:0});
 if(hist.length>120)hist.shift();drawChart();
 }catch(e){console.warn('poll hw/status 失败',e);}}
function applyTheme(t){const dark=t==='dark'||(t==='auto'&&matchMedia('(prefers-color-scheme: dark)').matches);
 document.body.classList.toggle('dark',dark);}
function applyFont(v){document.documentElement.style.fontSize=(14*v)+'px';
 const o=$('outFont');if(o)o.textContent=Math.round(v*100)+'%';}
async function openDataDir(){const r=await(await fetch('/api/openloc',{method:'POST',body:JSON.stringify({path:'D:\\ModelHub\\webui'})})).json();
 if(!r.ok)toast(r.error,r.hint);}
document.addEventListener('keydown',e=>{
 const typing=/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName||'');
 if(e.altKey&&/^[0-9]$/.test(e.key)){e.preventDefault();go((+e.key+9)%10);}
 else if(e.key==='/'&&!typing){e.preventDefault();go(1);setMtab('hf');$('hfq')?.focus();}
 else if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();go(3);$('msg').focus();}
 else if(e.key==='Escape'&&!typing){go(0);}});
// 先注册定时器，再做首次加载：任何一次加载抛错都不会让轮询停掉
setInterval(poll,3000);setInterval(pollProc,5000);setInterval(pollDl,3000);
load().then(loadSettings).catch(e=>console.error('load 失败',e));
loadChats().catch(e=>console.error('loadChats 失败',e));
poll();pollProc();pollDl();
</script></body></html>
"""

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            b = HTML.encode()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        elif u.path == "/api/models":
            h = hw()
            ms = []
            for m in MODELS:
                d = {k: m.get(k) for k in ("id", "name", "engine", "size", "size_gib", "tag", "uncensored",
                                            "speed", "ctx", "ctx_tokens", "note", "first_load",
                                            "ram_gib", "vram_gib", "file")}
                _sp = [float(x) for x in re.findall(r"[\d.]+", m.get("speed","")) if float(x) < 1000]
                d["speed_num"] = max(_sp) if _sp else 0
                d.update(exists=os.path.exists(m["file"]), startable=bool(m.get("cmd")),
                         placement=placement(m, h))
                ms.append(d)
            cur = live_running()
            self.send_json({"models": ms, "running": cur, "last": state.get("last")})
        elif u.path == "/api/engines":
            es = []
            for e in ENGINES:
                d = dict(e); d["online"] = http_ok(e["health"]) if e.get("health") else False
                es.append(d)
            self.send_json({"engines": es})
        elif u.path == "/api/hw": self.send_json(hw())
        elif u.path == "/api/status":
            cur = live_running()
            ext = ext_running() if not cur else None   # WebUI 自己没在跑、但端口上有模型 → 外部启动
            self.send_json({"p3425": port_open(settings.get("gateway_port",3425)),
                            "p8080": port_open(settings.get("api_port",8080)),
                            "api_port": settings.get("api_port",8080),
                            "gateway_port": settings.get("gateway_port",3425),
                            "running": cur, "last": state.get("last"),
                            "external": ext})
        elif u.path == "/api/logs":
            mid = parse_qs(u.query).get("model", [state["running"] or state.get("last")])[0]
            self.send_json({"log": log_tail(mid), "model": mid})
        elif u.path == "/api/settings":
            self.send_json({**settings, "presets": PRESETS, "web_port": PORT,
                            "push_channels": PUSH_CHANNELS})
        elif u.path == "/api/store":
            self.send_json({"store": HF_MODELS, "img": IMG_MODELS, "uncensored": UNCENSORED_MODELS})
        elif u.path == "/api/installed":
            self.send_json({"items": installed_models()})
        elif u.path == "/api/dl":
            d = dl_state()
            # 清理超过 24h 的已完成任务
            d["jobs"] = [j for j in d["jobs"] if j.get("status") in ("running", "paused") or (time.time() - j.get("finished", 0)) < 86400]
            save_dl_state(d)
            self.send_json({"jobs": d["jobs"]})
        elif u.path == "/api/chats":
            self.send_json(chats_load())
        elif u.path == "/api/hfsearch":
            q = parse_qs(u.query).get("q", [""])[0]
            self.send_json(hf_search(q))
        elif u.path == "/api/schedules":
            self.send_json({"items": load_json("schedules.json", {"items": []})["items"]})
        elif u.path == "/api/probe":
            self.send_json({"comfyui": port_open(8188),
                            "magnitude_mac": http_ok("http://127.0.0.1:10100/v1/models")})
        elif u.path == "/api/modelproc":
            self.send_json({"proc": model_proc()})
        elif u.path == "/api/agent":
            self.send_json(agent_load())
        elif u.path == "/api/skills":
            self.send_json({"skills": skills_load()["skills"]})
        elif u.path == "/api/chatstream":
            qs = parse_qs(u.query)
            try: msgs = json.loads(urllib.parse.unquote(qs.get("msgs", ["[]"])[0]))
            except Exception: msgs = []
            sent = False
            def on_chunk(d):
                nonlocal sent
                try:
                    if not sent:
                        sent = True
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "keep-alive")
                        self.end_headers()
                    self.wfile.write(("data: " + json.dumps(d, ensure_ascii=False) + "\n\n").encode())
                    self.wfile.flush()
                except Exception: pass
            chat_stream(msgs, on_chunk)
        else: self.send_response(404); self.end_headers()
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        try: body = json.loads(self.rfile.read(n) or b"{}")
        except Exception as e:
            body = {}
            log_exc(f"POST {self.path} 畸形 JSON", e)
        if self.path == "/api/start":
            self.send_json(start_model(body.get("id", ""), bool(body.get("switch")), bool(body.get("force"))))
        elif self.path == "/api/stop": self.send_json(stop_model())
        elif self.path == "/api/chat":
            msgs = body.get("messages") or [{"role": "user", "content": body.get("message", "")}]
            self.send_json(chat(msgs))
        elif self.path == "/api/chats": self.send_json(chat_sessions(body))
        elif self.path == "/api/chats/edit": self.send_json(chat_edit(body.get("id",""), body.get("idx",0), body.get("content","")))
        elif self.path == "/api/chats/del": self.send_json(chat_del(body.get("id",""), body.get("idx",0)))
        elif self.path == "/api/chats/regen": self.send_json(chat_regenerate(body.get("id",""), body.get("idx",0)))
        elif self.path == "/api/chats/append": self.send_json(chat_append(body.get("id",""), body.get("msg",{})))
        elif self.path == "/api/import": self.send_json(import_gguf(body.get("path","")))
        elif self.path == "/api/delmodel": self.send_json(remove_model(body.get("id","")))
        elif self.path == "/api/openloc": self.send_json(open_in_explorer(body.get("path","")))
        elif self.path == "/api/dl/add": self.send_json(dl_add(body))
        elif self.path == "/api/imgdl/files": self.send_json(img_model_files(body.get("repo", "")))
        elif self.path == "/api/imgdl": self.send_json(img_download(body.get("repo", ""), body.get("file", ""), body.get("kind", "")))
        elif self.path == "/api/dl/pause": self.send_json(dl_pause(body.get("id","")))
        elif self.path == "/api/dl/proxy_test": self.send_json(dl_proxy_test(body))
        elif self.path == "/api/dl/cancel": self.send_json(dl_cancel(body.get("id","")))
        elif self.path == "/api/dl/retry": self.send_json(dl_retry(body.get("id","")))
        elif self.path == "/api/dl/clear": self.send_json(dl_clear())
        elif self.path == "/api/settings":
            clean, error = validate_settings(body)
            if error: self.send_json(error); return
            note = None
            if "autostart" in clean and clean["autostart"] != settings.get("autostart"):
                note = apply_autostart(clean["autostart"])
            settings.update(clean); save("settings.json", settings)
            self.send_json({"ok": True, "settings": settings, "note": note})
        elif self.path == "/api/runsettings":
            self.send_json(run_settings_save(body.get("model", ""), body))
        elif self.path == "/api/pushtest":
            self.send_json(push_send(body.get("channel",""), "ModelHub 测试消息：" + time.strftime("%Y-%m-%d %H:%M:%S")))
        elif self.path == "/api/agent": self.send_json(agent_op(body))
        elif self.path == "/api/agent/run":
            self.send_json(agent_run(body.get("id",""), body.get("task","")))
        elif self.path == "/api/skills": self.send_json(skills_op(body))
        elif self.path == "/api/schedules":
            items = load_json("schedules.json", {"items": []})["items"]
            if "delete" in body:
                i = body["delete"]
                if 0 <= i < len(items): items.pop(i)
            elif body.get("when") and body.get("what"):
                items.append({"when": body["when"], "what": body["what"]})
            save("schedules.json", {"items": items}); self.send_json({"ok": True, "items": items})
        else: self.send_response(404); self.end_headers()

if __name__ == "__main__":
    dl_rescan()
    threading.Thread(target=dl_watch, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()