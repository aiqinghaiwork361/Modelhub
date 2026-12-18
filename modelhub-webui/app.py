#!/usr/bin/env python3
# ModelHub Web UI v3 - LocModel 全功能移植（设计语言同 LocModel v3.8），stdlib 为主，psutil 可选，pythonw 无黑窗运行。
import json, os, re, socket, subprocess, threading, time, urllib.request, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from modelhub_core.json_store import JsonStore
from modelhub_core.services.logs import tail as _tail_log
from modelhub_core.services import settings as settings_service
from modelhub_core.engines.native import build_native_plan

BASE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("MODELHUB_PORT", "8901"))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # pythonw 无控制台，子进程不带此标志会闪黑窗
DATA = os.environ.get("MODELHUB_DATA", BASE)            # 数据目录（对话/下载队列/技能/Agent 等）
CONFIG = os.environ.get("MODELHUB_CONFIG", BASE)          # 用户配置目录（设置/状态/计划）

try:
    import psutil  # 可选：模型进程资源监控、CPU 占用
except Exception:
    psutil = None

# Persistence is centralized in JsonStore: atomic replacement, path confinement,
# and per-file locking are shared by the legacy compatibility runtime and API.
_CONFIG_STORE = JsonStore(CONFIG)
_BASE_STORE = JsonStore(BASE)
_DATA_STORE = JsonStore(DATA)


def load_json(name, default):
    # User config/manifests win; the install directory is a read-only migration fallback.
    config_names = ("settings.json", "state.json", "schedules.json", "models.json", "engines.json")
    stores = [_CONFIG_STORE, _BASE_STORE] if name in config_names else [_BASE_STORE]
    missing = object()
    for store in stores:
        try:
            value = store.read(name, missing)
            if value is not missing:
                return value
        except Exception:
            return default
    return default


def load_data(name, default):
    try:
        return _DATA_STORE.read(name, default)
    except Exception:
        return default


def save_data(name, obj):
    try:
        _DATA_STORE.write(name, obj)
    except Exception as e:
        log_exc(f"save data {name}", e)

ENGINES = load_json("engines.json", {"engines": []})["engines"]
MODELS = load_json("models.json", {"models": []})["models"]
STATE_FILE = os.path.join(CONFIG, "state.json")
SETTINGS_FILE = os.path.join(CONFIG, "settings.json")
SCHED_FILE = os.path.join(CONFIG, "schedules.json")

def save(name, obj):
    try:
        store = _CONFIG_STORE if name in ("settings.json", "state.json", "schedules.json", "models.json", "engines.json") else _BASE_STORE
        store.write(name, obj)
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
    """Compatibility wrapper; validation rules live in the settings domain service."""
    return settings_service.validate(body, current=settings, presets=PRESETS,
                                     web_port=PORT, error_factory=err)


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
        try:
            launch_plan = build_native_plan(m, api_port=api_port,
                                            context=int(settings.get("ctx", 131072)))
        except (TypeError, ValueError) as e:
            return err(f"引擎启动参数校验失败：{e}",
                       "请检查对应引擎的 models.json 配置；Basalt / Strata 专有参数不会自动改写。")
        cmd = list(launch_plan.argv)
        log = open(os.path.join(BASE, f"run-{mid}.log"), "ab")
        # 模型要活过 WebUI：用 BREAKAWAY_FROM_JOB 脱离计划任务的 Job 对象，
        # 否则 Stop-ScheduledTask 重启 WebUI 时会把正在跑的模型一起杀掉。
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
        try:
            p = subprocess.Popen(cmd, cwd=launch_plan.cwd, stdout=log, stderr=subprocess.STDOUT,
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
    return _tail_log(BASE, str(mid or ""), n)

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
HTML = (Path(BASE) / "web" / "index.html").read_text(encoding="utf-8")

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