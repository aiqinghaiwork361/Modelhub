from __future__ import annotations
from typing import Any, Callable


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
    if "model_dir" in body: clean["model_dir"] = str(body["model_dir"])[:300]
    if "system_prompt" in body: clean["system_prompt"] = str(body["system_prompt"])[:4000]
    if "engine_paths" in body and isinstance(body["engine_paths"], dict):
        clean["engine_paths"] = {**current["engine_paths"],
            **{k: str(v)[:300] for k, v in body["engine_paths"].items() if k in current["engine_paths"]}}
    if "alerts" in body and isinstance(body["alerts"], dict):
        a = dict(current["alerts"])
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
        d = dict(current["downloads"])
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
        p = dict(current["push"])
        for k in ("telegram_token","telegram_chat","ntfy_topic","feishu_webhook","dingtalk_webhook","wechat_url","qq_url"):
            if k in body["push"]: p[k] = str(body["push"][k])[:300]
        clean["push"] = p
    # 任一核心参数被手动改动且未指定预设 -> 标记自定义
    if "preset" not in clean and any(k in clean for k in ("ctx","temperature","max_tokens")):
        match = next((k for k,v in presets.items()
                      if all(clean.get(f, current.get(f)) == v[f] for f in ("ctx","temperature","max_tokens"))), None)
        clean["preset"] = match or "custom"
    return clean, None
