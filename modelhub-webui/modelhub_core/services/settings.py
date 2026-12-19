from __future__ import annotations
import os
import re
from typing import Any, Callable

from modelhub_core.services.vram_plan import PRESET_RESERVE_MB, VRAM_PRESETS, normalize_vram

MAX_MODEL_DIRS = 16
MAX_PATH_LENGTH = 500


def _clean_path(value: Any) -> str:
    text = str(value or "").strip().strip('"').strip()
    if len(text) > 3:
        text = text.rstrip("\\/")
    return text[:MAX_PATH_LENGTH]


def _dir_key(path: str) -> str:
    """Dedupe key: slash style ignored; Windows paths also case-insensitive
    even when settings are edited/tested on a POSIX host."""
    normalized = path.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", normalized) or "\\" in path:
        return normalized.lower()
    return os.path.normcase(normalized)


def normalize_model_dirs(values: Any) -> list[str]:
    """Normalize a model-directory list (or ``;``/newline separated string).

    Order is preserved, empties dropped, duplicates removed case-insensitively
    with slash style ignored so ``D:\\Models`` and ``d:/models/`` collide.
    """
    if values is None:
        return []
    if isinstance(values, str):
        values = re.split(r"[;\n]", values)
    if not isinstance(values, (list, tuple)):
        return []
    dirs: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        cleaned = _clean_path(value)
        if not cleaned:
            continue
        key = _dir_key(cleaned)
        if key in seen:
            continue
        seen.add(key)
        dirs.append(cleaned)
        if len(dirs) >= MAX_MODEL_DIRS:
            break
    return dirs


def model_dirs_from(settings: dict[str, Any] | None) -> list[str]:
    """All configured model directories, primary (``model_dir``) first.

    ``model_dirs`` is the multi-directory setting; legacy ``model_dir``
    remains the primary/download directory and is kept in sync as
    ``model_dirs[0]``. Settings written before multi-directory support
    (only ``model_dir``) keep working unchanged.
    """
    settings = settings or {}
    dirs = normalize_model_dirs(settings.get("model_dirs"))
    primary = _clean_path(settings.get("model_dir"))
    if primary:
        key = _dir_key(primary)
        dirs = [primary] + [d for d in dirs if _dir_key(d) != key]
    return dirs[:MAX_MODEL_DIRS]


def primary_model_dir(settings: dict[str, Any] | None) -> str:
    dirs = model_dirs_from(settings)
    return dirs[0] if dirs else ""


def update(current: dict[str, Any], body: dict[str, Any], validator: Callable[[dict[str, Any]], tuple[dict[str, Any], Any]],
           allowed: tuple[str, ...]) -> tuple[dict[str, Any] | None, Any]:
    clean, error = validator(body)
    if error: return None, error
    # Never copy raw request values back over the validator's normalized values.
    # "allowed" remains in the signature for compatibility with older callers;
    # a field is persisted only when the domain validator explicitly returns it.
    result = dict(current)
    result.update(clean)
    return result, None


def validate(body, *, current, presets, web_port, error_factory):
    """返回 (clean, error_dict)。越界直接拒绝并给人话解决办法，不静默钳制。"""
    clean = {}
    def num(key, lo, hi, cast=float, label=""):
        if key not in body: return True
        try: v = cast(body[key])
        except Exception:
            clean["_err"] = error_factory(f"{label or key} 不是数字", f"填 {lo}–{hi} 之间的数字。"); return False
        if not (lo <= v <= hi):
            clean["_err"] = error_factory(f"{label or key} 超出范围：{v}", f"允许 {lo}–{hi}。改回范围内再保存。"); return False
        clean[key] = v; return True
    for args in [("ctx",8192,262144,int,"上下文长度"),("temperature",0,2,float,"温度"),
                 ("max_tokens",64,16384,int,"单次输出上限"),("api_port",1024,65535,int,"模型 API 端口"),
                 ("gateway_port",1024,65535,int,"Hermes 网关端口"),("font_scale",0.85,1.3,float,"字体缩放")]:
        if not num(*args): return clean, clean.pop("_err")
    effective_api_port = clean.get("api_port", current.get("api_port", 8080))
    effective_gateway_port = clean.get("gateway_port", current.get("gateway_port", 3425))
    if effective_api_port == effective_gateway_port:
        return None, error_factory("两个端口不能相同", "模型 API 与 Hermes 网关要用不同端口，比如 8080 和 3425。")
    if "api_port" in body and effective_api_port == web_port:
        return None, error_factory("模型 API 端口不能和 ModelHub 本身相同", f"ModelHub 占着 {web_port}，换一个，比如 8080。")
    if "preset" in body:
        if body["preset"] not in presets and body["preset"] != "custom":
            return {}, error_factory("未知预设档位", "选 快 / 长 / 极限，或自定义。")
        clean["preset"] = body["preset"]
        if body["preset"] in presets:
            for k in ("ctx","temperature","max_tokens"): clean.setdefault(k, presets[body["preset"]][k])
    if "theme" in body:
        if body["theme"] not in ("light","dark","auto"):
            return {}, error_factory("未知主题", "选 浅色 / 深色 / 跟随系统。")
        clean["theme"] = body["theme"]
    if "autostart" in body: clean["autostart"] = bool(body["autostart"])
    if "model_dirs" in body or "model_dir" in body:
        # model_dirs is authoritative when present. A legacy model_dir-only
        # save replaces the primary directory and preserves the rest, so
        # saving from an old single-directory form cannot wipe extra dirs.
        if "model_dirs" in body:
            raw_dirs = body["model_dirs"]
            if not isinstance(raw_dirs, (list, tuple, str)) or (
                    isinstance(raw_dirs, (list, tuple))
                    and any(not isinstance(item, str) for item in raw_dirs)):
                return {}, error_factory("模型目录格式不对",
                                         "model_dirs 要是目录路径组成的列表，比如 [\"D:\\\\ModelHub\\\\model\"]。")
            dirs = normalize_model_dirs(raw_dirs)
            if "model_dir" in body and _clean_path(body["model_dir"]):
                primary = _clean_path(body["model_dir"])
                key = _dir_key(primary)
                dirs = [primary] + [d for d in dirs if _dir_key(d) != key]
        else:
            primary = _clean_path(body["model_dir"])
            existing = model_dirs_from(current)
            rest = existing[1:] if existing else []
            key = _dir_key(primary) if primary else ""
            dirs = ([primary] if primary else []) + [
                d for d in rest if _dir_key(d) != key]
        clean["model_dirs"] = dirs[:MAX_MODEL_DIRS]
        clean["model_dir"] = clean["model_dirs"][0] if clean["model_dirs"] else ""
    if "system_prompt" in body: clean["system_prompt"] = str(body["system_prompt"])[:4000]
    if "engine_paths" in body:
        if not isinstance(body["engine_paths"], dict):
            return {}, error_factory("引擎路径格式不对",
                                     "engine_paths 要是 {引擎id: 路径}，比如 {\"llama.cpp\": \"D:\\\\ModelHub\\\\llama\"}。")
        current_paths = current.get("engine_paths")
        merged = dict(current_paths) if isinstance(current_paths, dict) else {}
        for key, value in body["engine_paths"].items():
            # New engine ids are accepted (engines can be added without a
            # settings migration); keys are constrained to id-shaped text.
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", key):
                return {}, error_factory(f"引擎 id 不合法：{key}",
                                         "引擎 id 只能用字母、数字、点、下划线和连字符。")
            if not isinstance(value, str):
                return {}, error_factory(f"引擎 {key} 的路径不是文字", "填引擎所在目录或可执行文件路径，留空表示清除。")
            merged[key] = _clean_path(value)
        clean["engine_paths"] = merged
    if "vram" in body:
        # 显存预算：preset 决定保留量（max 200 / balanced 1024 / safe 2048MB），
        # manual 才用手填 reserve_mb / budget_mb（0=自动：总显存-保留）。
        # off 表示不改启动参数。越界拒绝不钳制，与其它字段口径一致。
        if not isinstance(body["vram"], dict):
            return {}, error_factory("显存预算格式不对",
                                     "vram 要是 {preset, reserve_mb, budget_mb}，比如 {\"preset\": \"max\", \"reserve_mb\": 200, \"budget_mb\": 0}。")
        merged = normalize_vram(current.get("vram"))
        incoming = body["vram"]
        if "preset" in incoming:
            if incoming["preset"] not in VRAM_PRESETS:
                return {}, error_factory("未知显存预设",
                                         "选 max（拉满留 200MB）/ balanced（留 1GB）/ safe（留 2GB）/ manual（手动）/ off（关闭）。")
            merged["preset"] = incoming["preset"]
        for key, hi, label in (("reserve_mb", 8192, "显存保留量"), ("budget_mb", 262144, "显存预算上限")):
            if key in incoming:
                value = incoming[key]
                if isinstance(value, bool):
                    return {}, error_factory(f"{label} 不是数字", f"填 0–{hi} 之间的整数 MB。")
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    return {}, error_factory(f"{label} 不是数字", f"填 0–{hi} 之间的整数 MB。")
                if not 0 <= value <= hi:
                    return {}, error_factory(f"{label} 超出范围：{value}",
                                             f"允许 0–{hi} MB。改回范围内再保存。")
                merged[key] = value
        if merged["preset"] in PRESET_RESERVE_MB:
            # 预设档的保留量由预设决定，存规范值避免界面显示过期手填数；
            # 切到 manual 时就从这个值起改。
            merged["reserve_mb"] = PRESET_RESERVE_MB[merged["preset"]]
        clean["vram"] = merged
    if "alerts" in body and isinstance(body["alerts"], dict):
        a = dict(current.get("alerts") or {})
        for k, lo, hi in [("vram_pct",50,100),("ram_free_gib",0.5,16),("temp_c",60,100),("gpu_util_pct",50,100)]:
            if k in body["alerts"]:
                try: v = float(body["alerts"][k])
                except Exception: return {}, error_factory(f"告警阈值 {k} 不是数字", f"填 {lo}–{hi} 之间的数字。")
                if not (lo <= v <= hi): return {}, error_factory(f"告警阈值 {k} 超出范围：{v}", f"允许 {lo}–{hi}。")
                a[k] = v
        clean["alerts"] = a
    # ---- LocModel 移植新增字段 ----
    for k in ("art_dir","work_dir","hf_mirror","hf_token","github_prefix","hf_endpoint","accel_model"):
        if k in body: clean[k] = str(body[k])[:300]
    for k in ("thinking","chat_scroll","lang","close_action","nommap","accel"):
        if k in body: clean[k] = str(body[k])[:40]
    for k in ("restart_on_crash","api_lan","cpu_engine","minimize_tray","close_to_tray","tray"):
        if k in body: clean[k] = bool(body[k])
    for k in ("language","lang","accel","gh_prefix"):
        if k in body: clean[k] = str(body[k])[:300]
    if "run" in body and isinstance(body["run"], dict):
        runs = {}
        for model_id, options in list(body["run"].items())[:200]:
            if not isinstance(options, dict): continue
            clean_options = {}
            for key in ("ctx",):
                if key in options:
                    try:
                        value = int(options[key])
                        if 8192 <= value <= 262144: clean_options[key] = value
                    except (TypeError, ValueError): pass
            for key in ("thinking","nommap","accel"):
                if key in options: clean_options[key] = str(options[key])[:40]
            for key in ("restart_on_crash","flash_attn","spec_decode","api_lan","cpu_engine"):
                if key in options: clean_options[key] = bool(options[key])
            if clean_options: runs[str(model_id)[:120]] = clean_options
        clean["run"] = runs
    if "third_party" in body and isinstance(body["third_party"], list):
        tp = []
        for item in body["third_party"][:10]:
            if isinstance(item, dict) and item.get("name"):
                tp.append({"id": str(item.get("id") or f"tp{len(tp)}")[:30], "name": str(item["name"])[:60],
                           "base_url": str(item.get("base_url",""))[:200], "key": str(item.get("key",""))[:200],
                           "model": str(item.get("model",""))[:120]})
        clean["third_party"] = tp
    if "downloads" in body and isinstance(body["downloads"], dict):
        d = dict(current.get("downloads") or {})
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
        p = dict(current.get("push") or {})
        for k in ("telegram_token","telegram_chat","ntfy_topic","feishu_webhook","dingtalk_webhook","wechat_url","qq_url"):
            if k in body["push"]: p[k] = str(body["push"][k])[:300]
        clean["push"] = p
    # 任一核心参数被手动改动且未指定预设 -> 标记自定义
    if "preset" not in clean and any(k in clean for k in ("ctx","temperature","max_tokens")):
        match = next((k for k,v in presets.items()
                      if all(clean.get(f, current.get(f)) == v[f] for f in ("ctx","temperature","max_tokens"))), None)
        clean["preset"] = match or "custom"
    return clean, None
