#!/usr/bin/env python3
# ModelHub Web UI v3 - LocModel 全功能移植（设计语言同 LocModel v3.8），stdlib 为主，psutil 可选，pythonw 无黑窗运行。
import ipaddress, json, os, re, secrets, socket, subprocess, threading, time, urllib.request, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from modelhub_core.json_store import JsonStore
from modelhub_core.paths import data_dir, config_dir
from modelhub_core.legacy_storage import read_primary_with_legacy_fallback, write_primary
from modelhub_core.services.logs import tail as _tail_log
from modelhub_core.services import settings as settings_service
from modelhub_core.engines.native import build_native_plan
from modelhub_core.catalog import HF_MODELS, UNCENSORED_MODELS, IMG_MODELS
from modelhub_core import model_catalog
from modelhub_core.services.chat_sessions import ChatSessionService
from modelhub_core.services import agents as agent_service, skills as skill_service
from modelhub_core.services import chat_transport
from modelhub_core.services.process_inspector import ProcessInspector
from modelhub_core.services.process_manager import ProcessManager
from modelhub_core.services import download_transport, downloads as download_service
from modelhub_core.services.download_policy import build_public_download_job, is_retryable_public_download_job, public_download_job
from modelhub_core.services import model_registration
from modelhub_core.services.model_registration import build_llama_server_command
from modelhub_core.services.archive_install import extract_zip_safely

BASE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("MODELHUB_PORT", "8901"))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # pythonw 无控制台，子进程不带此标志会闪黑窗
DATA = os.environ.get("MODELHUB_DATA") or str(data_dir())  # 可变数据始终位于用户数据目录
CONFIG = os.environ.get("MODELHUB_CONFIG") or str(config_dir())  # 可单独覆盖配置目录
Path(DATA).mkdir(parents=True, exist_ok=True)
Path(CONFIG).mkdir(parents=True, exist_ok=True)

# ---- Legacy HTTP 入口鉴权 ----
# 默认只绑 loopback。绑非 loopback（如 0.0.0.0 局域网访问）必须同时显式设置
# MODELHUB_ALLOW_LAN=1 与 MODELHUB_TOKEN，缺一拒绝启动，避免无鉴权暴露到局域网。
# 设了 MODELHUB_TOKEN 后 /api/* 校验 Authorization: Bearer 或 X-ModelHub-Token；
# 未设令牌时（仅 loopback 绑定）拒绝非 loopback Origin，防跨站请求打本地接口。
def _is_loopback_host(host):
    host = str(host or "").strip().strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False

def legacy_token(env=None):
    env = os.environ if env is None else env
    return (env.get("MODELHUB_TOKEN") or env.get("MODELHUB_API_TOKEN") or "").strip()

def resolve_bind_host(env=None):
    env = os.environ if env is None else env
    host = (env.get("MODELHUB_HOST") or "127.0.0.1").strip()
    if _is_loopback_host(host):
        return host
    allow_lan = (env.get("MODELHUB_ALLOW_LAN") or "").strip().lower() in ("1", "true", "yes", "on")
    if not allow_lan or not legacy_token(env):
        raise ValueError(
            f"拒绝绑定非 loopback 地址 {host}：必须同时设置 MODELHUB_ALLOW_LAN=1 与 MODELHUB_TOKEN")
    return host

def request_authorized(headers, token=None):
    token = legacy_token() if token is None else token
    if not token:
        return True
    auth = headers.get("Authorization", "") or ""
    candidate = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    candidate = candidate or (headers.get("X-ModelHub-Token", "") or "").strip()
    return bool(candidate) and secrets.compare_digest(candidate, token)

def origin_allowed(headers):
    origin = (headers.get("Origin", "") or "").strip()
    if not origin:
        return True
    return _is_loopback_host(urlparse(origin).hostname or "")

try:
    import psutil  # 可选：模型进程资源监控、CPU 占用
except Exception:
    psutil = None

# Persistence is centralized in JsonStore: atomic replacement, path confinement,
# and per-file locking are shared by the legacy compatibility runtime and API.
_CONFIG_STORE = JsonStore(CONFIG)
_BASE_STORE = JsonStore(BASE)
_DATA_STORE = JsonStore(DATA)

# SQLite 单事实源钩子：modelhub_core.api 启动时注入 DB 读写，之后 save/load_data
# 对已注册文件只走 DB、不再双写 JSON（JSON 仅作首次迁移的读兼容）。
# 未注入时（legacy 独立运行）保持原 JSON 行为。钩子写失败只记 error.log，
# 不回退写 JSON，避免两边分叉后下次启动被 DB 静默覆盖。
_HOOK_MISSING = object()
_WRITE_HOOKS = {}
_LOAD_HOOKS = {}

def install_persistence_hooks(write_hooks=None, load_hooks=None):
    _WRITE_HOOKS.clear(); _WRITE_HOOKS.update(write_hooks or {})
    _LOAD_HOOKS.clear(); _LOAD_HOOKS.update(load_hooks or {})

def _hooked_load(name):
    hook = _LOAD_HOOKS.get(name)
    if hook is None:
        return _HOOK_MISSING
    try:
        value = hook()
    except Exception as e:
        log_exc(f"load hook {name}", e)
        return _HOOK_MISSING
    return _HOOK_MISSING if value is None else value


def load_json(name, default):
    hooked = _hooked_load(name)
    if hooked is not _HOOK_MISSING:
        return hooked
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
    hooked = _hooked_load(name)
    if hooked is not _HOOK_MISSING:
        return hooked
    try:
        return read_primary_with_legacy_fallback(_DATA_STORE, _BASE_STORE, name, default)
    except Exception as e:
        log_exc(f"load data {name}", e)
        return default


def save_data(name, obj):
    try:
        hook = _WRITE_HOOKS.get(name)
        if hook is not None:
            hook(obj)
        else:
            write_primary(_DATA_STORE, name, obj)
    except Exception as e:
        log_exc(f"save data {name}", e)

ENGINES = load_json("engines.json", {"engines": []})["engines"]
MODELS = load_json("models.json", {"models": []})["models"]
STATE_FILE = os.path.join(CONFIG, "state.json")
SETTINGS_FILE = os.path.join(CONFIG, "settings.json")
SCHED_FILE = os.path.join(CONFIG, "schedules.json")

def save(name, obj):
    try:
        hook = _WRITE_HOOKS.get(name)
        if hook is not None:
            hook(obj)
            return
        store = _CONFIG_STORE if name in ("settings.json", "state.json", "schedules.json", "models.json", "engines.json") else _DATA_STORE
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
    "api_port": 8080, "gateway_port": 3425, "model_dir": "",  # set in Settings; no machine-specific default
    "model_dirs": [],  # normalized below: model_dir is always model_dirs[0]
    "engine_paths": {e["id"]: e.get("path", "") for e in ENGINES},
    "autostart": True, "theme": "light", "font_scale": 1.0,
    "system_prompt": "你是一个乐于助人的本地 AI 助手，回答简洁准确。",
    "alerts": {"vram_pct": 92, "ram_free_gib": 2.0, "temp_c": 85, "gpu_util_pct": 98},
    "vram": {"preset": "max", "reserve_mb": 200, "budget_mb": 0},  # 显存预算：拉满留 200MB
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
_loaded_settings = load_json("settings.json", {})
settings = {**DEFAULT_SETTINGS, **_loaded_settings}
if "model_dirs" in _loaded_settings and "model_dir" not in _loaded_settings:
    settings["model_dir"] = ""  # multi-dir setting wins over the default primary
settings["alerts"] = {**DEFAULT_SETTINGS["alerts"], **(settings.get("alerts") or {})}
settings["engine_paths"] = {**DEFAULT_SETTINGS["engine_paths"], **(settings.get("engine_paths") or {})}
settings["vram"] = {**DEFAULT_SETTINGS["vram"], **(settings.get("vram") if isinstance(settings.get("vram"), dict) else {})}
for k, v in DEFAULT_SETTINGS.items():
    if k not in ("alerts", "engine_paths", "downloads", "vram") and not isinstance(v, dict):
        settings.setdefault(k, v)
settings.setdefault("downloads", {})
settings.setdefault("run", {})
settings.setdefault("model_settings", {})
settings.setdefault("third_party", [])
settings.setdefault("skills", [])
settings.setdefault("agent", {"tasks": []})
settings.setdefault("push", {})
_dirs = settings_service.model_dirs_from(settings)
settings["model_dirs"] = _dirs
settings["model_dir"] = _dirs[0] if _dirs else ""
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

def _health_url_allowed(url):
    """Health probes may target localhost or explicit private/loopback IPs only."""
    try:
        parsed = urllib.parse.urlsplit(str(url))
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        if parsed.username or parsed.password or parsed.fragment:
            return False
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost":
            return True
        # Never resolve arbitrary DNS names for health probes: no DNS rebinding
        # ambiguity and no public-network SSRF. Remote engines must use a private IP.
        ip = ipaddress.ip_address(host)
        return (ip.is_private or ip.is_loopback) and not (
            ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified
        )
    except (ValueError, TypeError):
        return False


class _NoHealthRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_ok(url, timeout=2):
    if not _health_url_allowed(url):
        return False
    try:
        opener = urllib.request.build_opener(_NoHealthRedirect)
        with opener.open(url, timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False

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
        import shutil; out["d_free"] = round(shutil.disk_usage(settings.get("model_dir") or os.path.expanduser("~")).free / 2**30, 1)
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
    elif not m.get("cmd"): verdict, hint = "不可启动", m.get("startable_reason") or "这个模型定性未证实，先确认再启用。"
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

_process_manager = ProcessManager(
    state=state, models=MODELS, settings=settings, lock=lock, data_dir=DATA,
    port_open=port_open, ext_running=lambda: _process_inspector.ext_running(),
    port_pid=lambda port: _process_inspector.port_pid(port),
    live_running=live_running, hardware=hw, placement=placement,
    build_native_plan=build_native_plan, save=save, no_window=NO_WINDOW,
    error_factory=err,
)

def stop_locked():
    return _process_manager.stop_locked()

def start_model(mid, switch=False, force=False):
    model = next((m for m in MODELS if m.get("id") == mid), None)
    if model is not None:
        if model_registration.refresh_generated_command(
                model, settings, ENGINES, vram_total_mb=hw().get("vram_total")):
            save("models.json", {"models": MODELS})
    else:
        # A startable unregistered discovery registers itself on first
        # start, keeping its stable scan id.
        discovered = next((m for m in installed_models()
                           if str(m.get("id")) == str(mid)
                           and m.get("tag") == "未登记"), None)
        if discovered is not None and not discovered.get("startable"):
            return err("该模型还不能启动",
                       discovered.get("startable_reason") or "先在设置页核对引擎路径。")
        if discovered is not None and discovered.get("cmd"):
            entry = model_registration.make_model_entry(
                discovered["path"], model_id=str(mid), name=discovered["name"],
                tag="已登记", note="模型目录扫描登记",
                settings=settings, engines=ENGINES,
                size_gib=float(discovered.get("size_gib") or 0),
                vram_total_mb=hw().get("vram_total"))
            MODELS.append(entry)
            save("models.json", {"models": MODELS})
    return _process_manager.start_model(mid, switch=switch, force=force)

def stop_model():
    return _process_manager.stop_model()

_process_inspector = ProcessInspector(settings=settings, models=MODELS, port_open=port_open, no_window=NO_WINDOW)
def api_models(): return _process_inspector.api_models()
def port_pid(port): return _process_inspector.port_pid(port)
def ext_running(): return _process_inspector.ext_running()

def chat(messages):
    return chat_transport.chat(messages, api_port=settings.get("api_port", 8080),
        system_prompt=settings.get("system_prompt", ""), temperature=settings.get("temperature", 0.7),
        max_tokens=settings.get("max_tokens", 1024), port_open=port_open, error_factory=err)

def chat_stream(messages, on_chunk):
    return chat_transport.chat_stream(messages, on_chunk, api_port=settings.get("api_port", 8080),
        system_prompt=settings.get("system_prompt", ""), temperature=settings.get("temperature", 0.7),
        max_tokens=settings.get("max_tokens", 1024), port_open=port_open, error_factory=err)

def log_tail(mid, n=60):
    # New logs live in the per-user data directory; fall back to legacy logs
    # without ever writing back into the installation directory.
    value = _tail_log(DATA, str(mid or ""), n)
    return value if value else _tail_log(BASE, str(mid or ""), n)

# ================= LocModel 移植：模型商店 / 下载 / 对话 / 技能 / Agent =================

_HF_BASE_CACHE = {"base": None, "t": 0.0}

def _reachable(host_url, timeout=3):
    """只探测经过公网 DNS 校验的 HTTPS 目标，并连接已校验 IP，避免探测器变成 SSRF。"""
    try:
        parsed = download_transport.validate_public_https_url(host_url)
        port = parsed.port or 443
        for address in download_transport.resolve_public_addresses(parsed.hostname, port):
            sock = None
            try:
                sock = socket.create_connection((address, port), timeout=timeout)
                return True
            except OSError:
                continue
            finally:
                if sock is not None:
                    sock.close()
        return False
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
    return download_transport.open_download(req, proxy=dl_proxy(), timeout=timeout)

def dl_job_status(jid):
    try:
        for j in dl_state()["jobs"]:
            if j["id"] == jid: return j.get("status")
    except Exception: pass
    return None

def dl_proxy_test(body):
    proxy = str(body.get("proxy") or dl_proxy()).strip()
    mirror = body.get("mirror") or (settings.get("downloads") or {}).get("mirror", "hf-mirror")
    return download_transport.test_proxy(proxy, mirror=mirror)

def hf_repo_files(repo, token=None, mirror=None):
    base = (mirror or hf_base()).rstrip("/")
    url = f"{base}/api/models/{repo}"
    headers = {"User-Agent": "ModelHub/3.0"}
    if token: headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urlopen_dl(req, timeout=12) as r: d = json.load(r)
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
        with urlopen_dl(req, timeout=15) as r: d = json.load(r)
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
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, "tunnel-manager.log"), "a", encoding="utf-8") as f:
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
    """Compatibility entry point; execution lives in modelhub_core.services.downloads."""
    return download_service.run_download(
        job, resolve_url=resolve_hf_url, settings=settings, data_dir=DATA,
        open_url=urlopen_dl, job_status=dl_job_status, report=_dl_report,
        done=_dl_done, register_model=register_downloaded_model,
    )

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
    # Every completed model download must enter the local model catalogue
    # with a generated launch command. Non-model assets (engine archives,
    # ComfyUI weights marked register=False, mmproj companions) are skipped
    # inside register_downloaded.
    if model_registration.classify_model_path(str(job.get("dest") or ""))["kind"]:
        register_downloaded_model(job)

def run_engine_install(job):
    """下载 llama.cpp / Strata / Magnitude 引擎 zip 并解压到数据目录 engines/。"""
    import zipfile
    eng_dir = os.path.join(DATA, "engines", job["engine_id"])
    os.makedirs(eng_dir, exist_ok=True)
    zip_path = os.path.join(eng_dir, "pkg.zip")
    sub = {**job, "url": job["url"], "dest": zip_path, "register": False}
    if not run_download(sub):
        return  # paused/cancelled downloads must never be treated as installed archives
    try:
        extract_zip_safely(zip_path, eng_dir)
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
    if not run_download(sub):
        return  # paused/cancelled downloads must never be treated as installed archives
    try:
        extract_zip_safely(zip_path, dest)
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
    """Return a configured llama-server executable that exists, else None."""
    engine = model_registration.resolve_engine("llama.cpp", settings, ENGINES)
    return engine["executable"] if engine["exists"] else None


def register_downloaded_model(job):
    """Register a completed model download with a generated launch command.

    The command comes from the configured engine path; when the engine is
    not installed yet it is a template that refreshes on discovery/start,
    so a download is never stranded with cmd=None.
    """
    return model_registration.register_downloaded(job, MODELS, settings, ENGINES, save,
                                                  vram_total_mb=hw().get("vram_total"))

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
    return model_catalog.parse_gguf_header(path)


def installed_models():
    # Backfill/refresh generated commands from current engine paths so a
    # fixed engine path revives models registered before it was set.
    hardware = hw()
    if model_registration.refresh_all(MODELS, settings, ENGINES,
                                      vram_total_mb=hardware.get("vram_total")):
        save("models.json", {"models": MODELS})
    return model_catalog.discover(MODELS, settings_service.model_dirs_from(settings),
                                  hardware, placement, settings=settings, engines=ENGINES)


def gguf_inspect(path):
    return model_catalog.inspect_gguf(path)


def import_gguf(path):
    return model_catalog.import_model(path, MODELS, save, err,
                                      settings=settings, engines=ENGINES,
                                      vram_total_mb=hw().get("vram_total"))


def remove_model(mid):
    if any(m.get("id") == mid for m in MODELS):
        result = model_catalog.remove_model(mid, MODELS, state.get("running"),
                                             stop_locked, save, err)
        if result.get("ok"):
            save("engines.json", {"engines": ENGINES})
        return result
    # Unregistered discovery: deletable only inside a configured model dir.
    discovered = next((m for m in installed_models()
                       if str(m.get("id")) == str(mid) and m.get("tag") == "未登记"), None)
    if discovered is None:
        return err("没找到这个模型", "刷新页面再试。")
    return model_catalog.delete_unregistered(
        str(discovered.get("path") or ""),
        settings_service.model_dirs_from(settings), err)


def open_in_explorer(path):
    if not path or not os.path.exists(path): return err("位置不存在", "文件可能被移动或删除了。")
    try:
        subprocess.Popen(["explorer", "/select,", path], creationflags=NO_WINDOW)
        return {"ok": True}
    except Exception as e:
        return err(f"打不开资源管理器：{e}", "手动打开文件夹看看。")

# ---- 对话（会话持久化到数据目录） ----
_chat_sessions = ChatSessionService(lambda: load_data("chats.json", {"sessions": []}),
                                      lambda value: save_data("chats.json", value))


def chats_load(): return _chat_sessions.load()
def chats_save(d): _chat_sessions.save(d)
def chat_sessions(op): return _chat_sessions.mutate(op)
def chat_append(sid, msg): return _chat_sessions.append(sid, msg)
def chat_edit(sid, idx, content): return _chat_sessions.edit(sid, idx, content)
def chat_del(sid, idx): return _chat_sessions.delete_message(sid, idx)
def chat_regenerate(sid, idx): return _chat_sessions.regenerate(sid, idx)

# ---- 技能 ----
def skills_load(): return load_data("skills.json", {"skills": []})
def skills_save(d): save_data("skills.json", d)

def skills_op(op):
    try:
        value = skill_service.mutate(skills_load(), op)
    except (ValueError, KeyError) as e:
        return err(str(e), "检查技能名称、内容或操作类型后重试。")
    skills_save(value)
    return {"ok": True, "skills": value["skills"]}

# ---- Agent ----
def agent_load(): return load_data("agent.json", {"tasks": []})
def agent_save(d): save_data("agent.json", d)

def agent_op(op):
    try:
        value = agent_service.mutate(agent_load(), op)
    except (ValueError, KeyError) as e:
        return err(str(e), "检查任务标题、任务编号或操作类型后重试。")
    agent_save(value)
    return {"ok": True, "tasks": value["tasks"]}

def agent_run(tid, task_text):
    """Compatibility entry point delegated to the Agent domain service."""
    value, result = agent_service.execute(
        agent_load(), tid, task_text,
        model_ready=port_open(settings.get("api_port", 8080)),
        work_dir=str(settings.get("work_dir") or ""),
        chat=chat,
    )
    agent_save(value)
    return result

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
            with download_transport.open_download(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "feishu" and p.get("feishu_webhook"):
            body = json.dumps({"msg_type": "text", "content": {"text": text[:4000]}}).encode()
            req = urllib.request.Request(p["feishu_webhook"], data=body, headers={"Content-Type": "application/json"})
            with download_transport.open_download(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "dingtalk" and p.get("dingtalk_webhook"):
            body = json.dumps({"msgtype": "text", "text": {"content": text[:4000]}}).encode()
            req = urllib.request.Request(p["dingtalk_webhook"], data=body, headers={"Content-Type": "application/json"})
            with download_transport.open_download(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "ntfy" and p.get("ntfy_topic"):
            req = urllib.request.Request(f"https://ntfy.sh/{p['ntfy_topic']}", data=text[:4000].encode(), method="POST")
            with download_transport.open_download(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "wechat" and p.get("wechat_url"):
            req = urllib.request.Request(p["wechat_url"], data=text[:4000].encode())
            with download_transport.open_download(req, timeout=10) as r: return {"ok": r.status == 200}
        if channel == "qq" and p.get("qq_url"):
            req = urllib.request.Request(p["qq_url"], data=text[:4000].encode())
            with download_transport.open_download(req, timeout=10) as r: return {"ok": r.status == 200}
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


def model_loaded():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{settings.get('api_port',8080)}/v1/models", timeout=1) as r:
            d = json.load(r)
        st = ((d.get("data") or [{}])[0].get("status") or {}).get("value")
        return st in (None, "loaded")
    except Exception:
        return False

# ================= Basalt 风格工作台 =================
def _log_tail_text(mid, max_bytes=524288):
    if not mid: return "", None
    path = os.path.join(BASE, f"run-{mid}.log")
    try:
        size = os.path.getsize(path); mtime = os.path.getmtime(path)
        with open(path, "rb") as f:
            if size > max_bytes: f.seek(size - max_bytes)
            return f.read().decode("utf-8", "ignore"), mtime
    except Exception:
        return "", None

def console_metrics(mid, running):
    """从 Basalt 运行日志解析真实速度：live 行=实时，done 行=最近一次完成。拿不到就 None，不编造。"""
    text, mtime = _log_tail_text(mid)
    out = {"decode_tps": None, "decode_kind": None, "prefill_tps": None, "prefill_kind": None,
           "last_prompt_tokens": None, "last_cached_tokens": None, "last_gen_tokens": None,
           "ctx_used": None, "ctx_ceiling": None, "ctx_config": None, "expert_hit_pct": None,
           "expert_total": None, "log_age_s": round(time.time() - mtime, 1) if mtime else None}
    if not text: return out
    for m in re.finditer(r"ctx=(\d+)", text): out["ctx_config"] = int(m.group(1))
    for m in re.finditer(r"ceiling=(\d+)", text): out["ctx_ceiling"] = int(m.group(1))
    for m in re.finditer(r"expert-profile=\S*?(\d+)x(\d+)\.prof", text):
        out["expert_total"] = int(m.group(1)) * int(m.group(2))
    done = None
    for m in re.finditer(r"done\s+pp=(\d+)/(\d+)c\s+([\d.]+)s\s+(?:([\d.]+)t/s\s+)?tg=(\d+)\s+([\d.]+)t/s.*?hit=([\d.]+)%", text):
        done = m
    if done:
        out["last_prompt_tokens"] = int(done.group(1)); out["last_cached_tokens"] = int(done.group(2))
        out["last_gen_tokens"] = int(done.group(5))
        out["ctx_used"] = int(done.group(1)) + int(done.group(5))
        out["decode_tps"] = float(done.group(6)); out["decode_kind"] = "最近一次完成"
        out["expert_hit_pct"] = float(done.group(7))
        if done.group(4):
            out["prefill_tps"] = float(done.group(4)); out["prefill_kind"] = "最近一次完成"
    for m in re.finditer(r"read\s+pp=(\d+)/(\d+)\s+([\d.]+)t/s", text):
        out["prefill_tps"] = float(m.group(3)); out["prefill_kind"] = "最近一次预填充"
        out["ctx_used"] = int(m.group(2))
    live = None
    for m in re.finditer(r"live \| s\d+ tg=(\d+)/(\d+)\s+([\d.]+)t/s", text): live = m
    # 日志 10 秒内有更新且模型在跑，才把 live 行标成实时
    if live and running and mtime and time.time() - mtime < 10:
        out["decode_tps"] = float(live.group(3)); out["decode_kind"] = "实时生成中"
    return out

try:
    import psutil as _ps; _ps.cpu_percent(interval=None)  # 预热，避免首读 0%
except Exception: pass

def console_data():
    cur = live_running()
    ext = ext_running() if not cur else None
    mid = cur or (ext or {}).get("id") or state.get("last")
    m = next((x for x in MODELS if x["id"] == mid), None)
    api_port = settings.get("api_port", 8080)
    p_api = port_open(api_port)
    running = bool(cur or (ext and p_api))
    basalt = next((e for e in ENGINES if "basalt" in (e.get("id", "") + e.get("name", "")).lower()), None)
    return {
        "hw": hw(), "running": running, "running_id": cur or (ext or {}).get("id"),
        "external": bool(ext), "model_loaded": model_loaded() if p_api else False,
        "api_port": api_port, "gateway_port": settings.get("gateway_port", 3425),
        "p_gateway": port_open(settings.get("gateway_port", 3425)),
        "p_comfyui": port_open(8188), "api_lan": bool(settings.get("api_lan")),
        "since": state.get("since") if cur else None,
        "model": {k: (m or {}).get(k) for k in ("id", "name", "engine", "ctx", "ctx_tokens", "alias", "speed")} if m else None,
        "ext_model": (ext or {}).get("model"),
        "metrics": console_metrics(mid, running),
        "models": [{"id": x["id"], "name": x["name"], "ctx": x.get("ctx"), "startable": bool(x.get("cmd")),
                    "exists": os.path.exists(x["file"])} for x in MODELS if x.get("cmd")],
        "engine_version": (basalt or {}).get("version"),
        "proc": model_proc(),
    }

# ================= HTML =================
HTML = (Path(BASE) / "web" / "index.html").read_text(encoding="utf-8")
CONSOLE_HTML = (Path(BASE) / "web" / "console.html").read_text(encoding="utf-8")

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, status=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def _guard(self):
        """True 放行。静态页不含数据不拦；/api/* 按令牌/Origin 规则校验。"""
        if not urlparse(self.path).path.startswith("/api/"):
            return True
        token = legacy_token()
        if token:
            if request_authorized(self.headers, token):
                return True
            self.send_json({"ok": False, "error": "令牌无效或缺失",
                            "hint": "带 Authorization: Bearer <MODELHUB_TOKEN> 或 X-ModelHub-Token 头。"}, status=401)
            return False
        if not origin_allowed(self.headers):
            self.send_json({"ok": False, "error": "Origin 不允许",
                            "hint": "未设令牌时本地接口只接受本机页面请求。"}, status=403)
            return False
        return True
    def do_GET(self):
        if not self._guard(): return
        u = urlparse(self.path)
        if u.path == "/console" or u.path == "/":
            b = CONSOLE_HTML.encode()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        elif u.path == "/hub":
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
        elif u.path == "/api/console": self.send_json(console_data())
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
            self.send_json({"jobs": [public_download_job(job) for job in d["jobs"]]})
        elif u.path == "/api/chats":
            self.send_json(chats_load())
        elif u.path == "/api/hfsearch":
            q = parse_qs(u.query).get("q", [""])[0]
            self.send_json(hf_search(q))
        elif u.path == "/api/schedules":
            self.send_json({"items": load_json("schedules.json", {"items": []})["items"]})
        elif u.path == "/api/probe":
            self.send_json({"comfyui": port_open(8188),
                            "magnitude_mac": http_ok(settings.get("magnitude_url") or "http://127.0.0.1:10100/v1/models")})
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
        if not self._guard(): return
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
        elif self.path == "/api/dl/add":
            try:
                public_job = build_public_download_job(body)
            except ValueError as e:
                self.send_json({"ok": False, "error": str(e)}, 400)
            else:
                self.send_json(dl_add(public_job))
        elif self.path == "/api/imgdl/files": self.send_json(img_model_files(body.get("repo", "")))
        elif self.path == "/api/imgdl": self.send_json(img_download(body.get("repo", ""), body.get("file", ""), body.get("kind", "")))
        elif self.path == "/api/dl/pause": self.send_json(dl_pause(body.get("id","")))
        elif self.path == "/api/dl/proxy_test": self.send_json(dl_proxy_test(body))
        elif self.path == "/api/dl/cancel": self.send_json(dl_cancel(body.get("id","")))
        elif self.path == "/api/dl/retry":
            jid = body.get("id", "")
            job = next((item for item in dl_state().get("jobs", []) if item.get("id") == jid), None)
            if not is_retryable_public_download_job(job):
                self.send_json({"ok": False, "error": "仅允许重试普通 Hugging Face 下载任务"}, 403)
            else:
                self.send_json(dl_retry(jid))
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

def make_server(host, port):
    if ":" in host:  # IPv6 loopback 需要 AF_INET6
        class _Server6(ThreadingHTTPServer):
            address_family = socket.AF_INET6
        return _Server6((host, port), H)
    return ThreadingHTTPServer((host, port), H)

if __name__ == "__main__":
    try:
        bind_host = resolve_bind_host()
    except ValueError as e:
        log_exc("bind", e)
        raise SystemExit(str(e))
    dl_rescan()
    threading.Thread(target=dl_watch, daemon=True).start()
    make_server(bind_host, PORT).serve_forever()