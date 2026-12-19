"""Model catalogue and GGUF metadata operations, independent of the legacy HTTP runtime."""
from __future__ import annotations

import os
import re
import struct
from pathlib import Path
from typing import Any, Callable


def parse_gguf_header(path: str | Path) -> dict[str, Any]:
    """Read GGUF v2/v3 metadata using the official metadata value-type mapping."""
    info: dict[str, Any] = {"valid": False, "version": None, "quant": None, "layers": None,
                            "moe": False, "experts": None, "single": True, "arch": None}
    try:
        with open(path, "rb") as stream:
            if stream.read(4) != b"GGUF":
                return info

            def read_exact(size: int) -> bytes:
                value = stream.read(size)
                if len(value) != size:
                    raise ValueError("Truncated GGUF metadata")
                return value

            def read_u32() -> int:
                return int.from_bytes(read_exact(4), "little")

            def read_u64() -> int:
                return int.from_bytes(read_exact(8), "little")

            def read_string() -> str:
                size = read_u64()
                if size > 16 * 1024 * 1024:
                    raise ValueError("GGUF metadata string is too large")
                return read_exact(size).decode("utf-8", "replace")

            def read_value(kind: int):
                # GGUFMetadataValueType: UINT8, INT8, UINT16, INT16, UINT32,
                # INT32, FLOAT32, BOOL, STRING, ARRAY, UINT64, INT64, FLOAT64.
                if kind == 0: return int.from_bytes(read_exact(1), "little")
                if kind == 1: return int.from_bytes(read_exact(1), "little", signed=True)
                if kind == 2: return int.from_bytes(read_exact(2), "little")
                if kind == 3: return int.from_bytes(read_exact(2), "little", signed=True)
                if kind == 4: return int.from_bytes(read_exact(4), "little")
                if kind == 5: return int.from_bytes(read_exact(4), "little", signed=True)
                if kind == 6: return struct.unpack("<f", read_exact(4))[0]
                if kind == 7: return bool(int.from_bytes(read_exact(1), "little"))
                if kind == 8: return read_string()
                if kind == 9:
                    item_type = read_u32()
                    count = read_u64()
                    if count > 1_000_000:
                        raise ValueError("GGUF metadata array is too large")
                    for _ in range(count):
                        read_value(item_type)
                    return None
                if kind == 10: return read_u64()
                if kind == 11: return int.from_bytes(read_exact(8), "little", signed=True)
                if kind == 12: return struct.unpack("<d", read_exact(8))[0]
                raise ValueError(f"Unsupported GGUF metadata type: {kind}")

            version = read_u32()
            if version not in (2, 3):
                raise ValueError(f"Unsupported GGUF version: {version}")
            read_u64()  # tensor count
            count = read_u64()
            if count > 100_000:
                raise ValueError("GGUF metadata entry count is too large")
            info["version"] = version
            for _ in range(count):
                key = read_string()
                value = read_value(read_u32())
                if key == "general.architecture":
                    info["arch"] = value
                elif key.endswith(".block_count"):
                    info["layers"] = value
                elif key.endswith(".expert_count") or key == "expert_count":
                    info["experts"] = value
                elif key.endswith(".expert_used_count") or key.endswith(".experts_per_token"):
                    info["moe"] = True
            info["moe"] = info["moe"] or (info.get("experts") or 0) > 1
            info["valid"] = True
    except (OSError, ValueError, struct.error, OverflowError):
        pass
    return info


def inspect_gguf(path: str) -> dict[str, Any]:
    if not path or not os.path.exists(path):
        return {"ok": False, "error": "文件不存在"}
    info = parse_gguf_header(path)
    if not info.get("valid"):
        return {"ok": False, "error": "文件不是有效的 GGUF v2/v3 文件"}
    size = round(os.path.getsize(path) / 2**30, 1)
    match = re.search(r"(Q\d+_[A-Z_0-9]+|UD-[A-Z0-9_]+|IQ\d+_[A-Z0-9_]+|F16|F32|BF16)", path, re.I)
    quant = match.group(1) if match else info.get("quant")
    return {"ok": True, "name": os.path.basename(path), "size_gib": size,
            "quant": quant or "未知", "arch": info.get("arch"),
            "layers": info.get("layers"), "moe": info.get("moe", False),
            "experts": info.get("experts"), "single_file": True,
            "vram_gib": round(size * 0.55, 1) if quant and "Q" in str(quant) else round(size, 1),
            "ram_gib": round(size * 1.1, 1)}


def discover(models: list[dict[str, Any]], model_dir: str, hardware: dict[str, Any],
             placement: Callable[[dict[str, Any], dict[str, Any]], Any]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for model in models:
        identity = str(model.get("id") or "")
        if identity in seen: continue
        seen.add(identity)
        file_path = str(model.get("file") or "")
        exists = os.path.exists(file_path)
        size = round(os.path.getsize(file_path) / 2**30, 1) if exists else 0
        place = placement(model, hardware) if exists else None
        speeds = [float(value) for value in re.findall(r"[\d.]+", str(model.get("speed", ""))) if float(value) < 1000]
        output.append({"id": identity, "name": model.get("name", identity), "path": file_path,
            "engine": model.get("engine", ""), "exists": exists, "size_gib": size,
            "tag": model.get("tag", ""), "uncensored": model.get("uncensored", False),
            "startable": bool(model.get("cmd")), "note": model.get("note", ""),
            "speed": model.get("speed", ""), "speed_num": max(speeds) if speeds else 0,
            "vram_gib": model.get("vram_gib"), "ram_gib": model.get("ram_gib"), "placement": place})
    if model_dir and os.path.isdir(model_dir):
        registered = {os.path.basename(str(model.get("file") or "")).lower() for model in models}
        for filename in sorted(os.listdir(model_dir)):
            if not filename.lower().endswith(".gguf") or filename.lower() in registered: continue
            file_path = os.path.join(model_dir, filename)
            try: size = round(os.path.getsize(file_path) / 2**30, 1)
            except OSError: size = 0
            probe = {"id": "scan-" + filename[:40], "vram_gib": max(2, round(size * 0.5, 1)),
                     "ram_gib": max(4, round(size * 1.2, 1)), "size_gib": size,
                     "first_load": "未知", "cmd": None}
            output.append({"id": probe["id"], "name": filename[:-5], "path": file_path,
                "engine": "llama.cpp", "exists": True, "size_gib": size, "tag": "未登记",
                "uncensored": False, "startable": False, "note": "在模型目录发现，未在 models.json 登记",
                "speed": "未测速", "speed_num": 0, "vram_gib": probe["vram_gib"],
                "ram_gib": probe["ram_gib"], "placement": placement(probe, hardware)})
    return output


def import_gguf(path: str, models: list[dict[str, Any]], save: Callable[[str, Any], None],
                error: Callable[[str, str], dict[str, Any]]) -> dict[str, Any]:
    if not path: return error("没给文件路径", "在模型页点「导入本地 GGUF」选一个 .gguf 文件。")
    path = path.strip('"')
    if not os.path.exists(path): return error("文件不存在", f"检查路径 {path} 是否还在。")
    if not path.lower().endswith(".gguf"): return error("不是 GGUF 文件", "只支持 .gguf；safetensors 先转换再导入。")
    info = inspect_gguf(path)
    if not info.get("ok"): return info
    identity = "imp-" + re.sub(r"[^a-z0-9]+", "-", os.path.basename(path).lower())[:40]
    for model in models:
        if str(model.get("file", "")).lower() == path.lower():
            return {"ok": True, "id": model["id"], "already": True}
    size = info["size_gib"]
    models.append({"id": identity, "name": info["name"].replace(".gguf", ""), "engine": "llama.cpp",
        "cmd": None, "file": path, "note": f"本地导入 · {info.get('quant','?')}",
        "size": f"{size} GiB", "size_gib": size, "tag": "已导入", "uncensored": False,
        "speed": "未测速", "ctx": "未知", "ctx_tokens": 0, "first_load": "未知",
        "ram_gib": info["ram_gib"], "vram_gib": info["vram_gib"]})
    save("models.json", {"models": models})
    return {"ok": True, "id": identity, "info": info}


def remove_model(model_id: str, models: list[dict[str, Any]], running_id: str | None,
                 stop_running: Callable[[], None], save: Callable[[str, Any], None],
                 error: Callable[[str, str], dict[str, Any]]) -> dict[str, Any]:
    model = next((item for item in models if item.get("id") == model_id), None)
    if not model: return error("没找到这个模型", "刷新页面再试。")
    if running_id == model_id: stop_running()
    removed_file = None
    file_path = str(model.get("file") or "")
    if file_path and os.path.exists(file_path):
        try:
            os.remove(file_path)
            removed_file = file_path
        except OSError:
            pass
    models[:] = [item for item in models if item.get("id") != model_id]
    save("models.json", {"models": models})
    return {"ok": True, "removed_file": removed_file}
