"""VRAM budget planning: how much of a model to offload to the GPU.

Pure functions only -- no I/O, no hardware probing. Callers supply the
measured total/used VRAM (``hw()`` in app.py) and the model facts
(GGUF header parse / registry entry).

Estimation model (deliberately conservative, all figures in MiB):

* ``usable_mb`` is the budget the model process may occupy:
  ``total - reserve`` (preset reserve: max=200, balanced=1024, safe=2048;
  manual uses the configured ``reserve_mb``, and a positive manual
  ``budget_mb`` additionally caps the budget). Already-used VRAM beyond
  the reserve (e.g. a game) eats into the budget; usage within the
  reserve is assumed to be the desktop the reserve exists for.
* Runtime overhead (CUDA context, compute buffers, fragmentation) is
  charged *inside* the budget: ``max(512, 5% of usable)``. That is what
  makes the ``max`` preset honest -- the target steady-state occupancy is
  ``total - 200`` including overhead, not weights alone.
* Weights are spread evenly over ``layers + 1`` units (the +1 is the
  output/embedding layer llama.cpp counts in ``-ngl``; ``-ngl layers+1``
  means everything on GPU).
* KV cache: ``ctx * layers * kv_bytes_per_token_per_layer``. The default
  assumption is 2048 B/token/layer at f16 (K+V, GQA kv-dim 512), scaled
  by kv type (q8_0=1/2, q4_0=1/4). Hybrid-attention models use less,
  wide-GQA dense models more; override per model via
  ``kv_bytes_per_token_per_layer``. KV follows the offloaded layers:
  layers on CPU keep their KV in RAM.
* MoE models use the ``-ngl layers+1 --n-cpu-moe M`` recipe: attention
  and shared weights all on GPU, expert weights of the first ``M``
  layers on CPU. Experts are assumed to be ``expert_fraction`` of the
  file (default 0.8 -- A3B-class models are expert-dominated); override
  per model. If even the non-expert part + KV + overhead exceeds the
  budget, fall back to partial ``-ngl`` with all experts on CPU.
* Unknown layer count is estimated from file size and flagged
  ``estimated_layers``; treat the resulting ``-ngl`` as approximate.

Basalt/Strata have their own placement strategies, so the plan only
reports a suggested budget for them -- launch commands are never
rewritten for those engines.
"""
from __future__ import annotations

import math
from typing import Any

PRESET_RESERVE_MB = {"max": 200, "balanced": 1024, "safe": 2048}
VRAM_PRESETS = ("max", "balanced", "safe", "manual", "off")
DEFAULT_VRAM = {"preset": "max", "reserve_mb": 200, "budget_mb": 0}

OVERHEAD_MIN_MB = 512
OVERHEAD_FRACTION = 0.05
DEFAULT_KV_BYTES_PER_TOKEN_PER_LAYER = 2048  # f16, K+V, kv-dim 512
KV_TYPE_FACTOR = {"f16": 1.0, "bf16": 1.0, "q8_0": 0.5, "q4_0": 0.25, "q4_1": 0.25}
DEFAULT_EXPERT_FRACTION = 0.8
DEFAULT_CTX = 32768


def normalize_vram(raw: Any) -> dict[str, Any]:
    """Coerce a stored/requested vram setting into the canonical shape.

    Tolerant (used for display/planning); strict range validation lives
    in services/settings.py. Non-manual presets report their preset
    reserve so the UI never shows a stale hand-typed value.
    """
    raw = raw if isinstance(raw, dict) else {}
    preset = raw.get("preset") if raw.get("preset") in VRAM_PRESETS else DEFAULT_VRAM["preset"]

    def _int(key: str, default: int) -> int:
        try:
            value = int(raw.get(key, default))
        except (TypeError, ValueError):
            return default
        return value if value >= 0 else default

    reserve = _int("reserve_mb", DEFAULT_VRAM["reserve_mb"])
    if preset in PRESET_RESERVE_MB:
        reserve = PRESET_RESERVE_MB[preset]
    return {"preset": preset, "reserve_mb": reserve,
            "budget_mb": _int("budget_mb", 0)}


def effective_reserve_mb(vram: dict[str, Any]) -> int:
    if vram["preset"] in PRESET_RESERVE_MB:
        return PRESET_RESERVE_MB[vram["preset"]]
    return int(vram.get("reserve_mb") or 0)


def estimate_layers(size_gib: float) -> int:
    """Rough layer count from file size when the header is unknown."""
    return max(12, min(80, round(16 + float(size_gib) * 1.2)))


def _num(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def plan(model: dict[str, Any] | None, total_vram_mb: Any = None,
         used_mb: Any = None, settings: dict[str, Any] | None = None,
         ctx: Any = None, kv_type: str | None = None) -> dict[str, Any]:
    """Compute an offload plan. See module docstring for the model.

    ``settings`` may be the full settings dict or just its ``vram``
    sub-dict. ``model`` keys: size_gib, layers, moe, experts, engine,
    expert_fraction, kv_bytes_per_token_per_layer.
    """
    model = model or {}
    settings = settings or {}
    vram = normalize_vram(settings.get("vram") if "vram" in settings else settings)
    preset = vram["preset"]
    reserve = effective_reserve_mb(vram)
    warnings: list[str] = []

    size_gib = _num(model.get("size_gib")) or 0.0
    size_mb = size_gib * 1024
    layers_raw = _num(model.get("layers"))
    estimated_layers = not layers_raw or layers_raw <= 0
    layers = int(layers_raw) if not estimated_layers else estimate_layers(size_gib)
    if estimated_layers and size_gib > 0:
        warnings.append(f"层数未知，按文件大小估算为 {layers} 层，-ngl 仅供参考。")
    moe = bool(model.get("moe")) or (_num(model.get("experts")) or 0) > 1
    engine = str(model.get("engine") or "llama.cpp")
    ctx_tokens = int(_num(ctx) or _num(settings.get("ctx")) or DEFAULT_CTX)
    kv_kind = str(kv_type or model.get("kv_type") or "f16").lower()
    kv_factor = KV_TYPE_FACTOR.get(kv_kind)
    if kv_factor is None:
        warnings.append(f"未知 KV 类型 {kv_kind}，按 f16 估算。")
        kv_kind, kv_factor = "f16", 1.0
    kv_bytes = _num(model.get("kv_bytes_per_token_per_layer")) \
        or DEFAULT_KV_BYTES_PER_TOKEN_PER_LAYER
    kv_total_mb = ctx_tokens * layers * kv_bytes * kv_factor / (1024 * 1024)

    total = _num(total_vram_mb)
    used = _num(used_mb) or 0.0
    result: dict[str, Any] = {
        "preset": preset, "reserve_mb": reserve, "budget_mb": vram["budget_mb"],
        "total_vram_mb": int(total) if total else None,
        "used_mb": int(used), "usable_mb": None, "overhead_mb": None,
        "ctx": ctx_tokens, "kv_type": kv_kind, "kv_total_mb": round(kv_total_mb),
        "size_gib": size_gib, "total_layers": layers,
        "estimated_layers": estimated_layers, "moe": moe, "engine": engine,
        "offload_layers": None, "ngl": None, "n_cpu_moe": None,
        "est_vram_mb": None, "est_ram_mb": None,
        "args": {}, "warnings": warnings,
        "assumptions": {
            "overhead": f"max({OVERHEAD_MIN_MB}MB, 可用显存的 {int(OVERHEAD_FRACTION * 100)}%)，计入预算内",
            "kv_bytes_per_token_per_layer": kv_bytes,
            "expert_fraction": _num(model.get("expert_fraction")) or DEFAULT_EXPERT_FRACTION,
            "weights": "按 layers+1 均摊（+1 为输出层，-ngl 上限即 layers+1）",
        },
    }
    if preset == "off":
        warnings.append("显存预算已关闭，不改启动参数。")
        return result
    if not total or total <= 0:
        warnings.append("拿不到显卡总显存（未检测到 NVIDIA 显卡或驱动未就绪），无法计算 offload 层数，未改启动参数。")
        return result
    if size_mb <= 0:
        warnings.append("模型大小未知，无法计算 offload 层数。")
        return result

    usable = total - reserve
    if preset == "manual" and vram["budget_mb"] > 0:
        if vram["budget_mb"] > usable:
            warnings.append(
                f"手动预算 {vram['budget_mb']}MB 超过总显存减保留的 {int(usable)}MB，按后者算。")
        usable = min(usable, float(vram["budget_mb"]))
    excess_used = max(0.0, used - reserve)
    if excess_used > 0:
        usable -= excess_used
        warnings.append(
            f"当前已用显存 {int(used)}MB 超出保留 {reserve}MB，超出部分从预算里扣。")
    usable = max(0.0, usable)
    overhead = max(OVERHEAD_MIN_MB, usable * OVERHEAD_FRACTION)
    result["usable_mb"] = round(usable)
    result["overhead_mb"] = round(overhead)
    if usable <= overhead:
        warnings.append("可用显存连运行开销都不够，全部放内存（-ngl 0）。")

    units = layers + 1
    per_unit_mb = size_mb / units
    kv_per_layer_mb = kv_total_mb / layers if layers else 0.0
    avail = max(0.0, usable - overhead)

    ngl: int
    n_cpu_moe: int | None = None
    est_vram: float
    est_ram: float
    if moe:
        expert_fraction = min(0.95, max(0.0, result["assumptions"]["expert_fraction"]))
        expert_mb = size_mb * expert_fraction
        shared_mb = size_mb - expert_mb
        fixed = shared_mb + kv_total_mb
        if fixed <= avail:
            # -ngl all + experts of the first M layers on CPU.
            per_layer_expert = expert_mb / layers if layers else expert_mb
            fit = int(avail - fixed) // int(per_layer_expert) if per_layer_expert >= 1 else layers
            fit = max(0, min(layers, fit))
            n_cpu_moe = layers - fit
            ngl = units
            est_vram = overhead + fixed + fit * per_layer_expert
            est_ram = n_cpu_moe * per_layer_expert
        else:
            warnings.append("非专家权重+KV 已超预算，退回部分 -ngl 且专家全放 CPU。")
            n_cpu_moe = layers
            ngl = max(0, min(units, int(avail // (per_unit_mb + kv_per_layer_mb))
                             if per_unit_mb + kv_per_layer_mb > 0 else 0))
            gpu_layers = min(ngl, layers)
            est_vram = overhead + ngl * per_unit_mb * (1 - expert_fraction) \
                + gpu_layers * kv_per_layer_mb
            est_ram = size_mb - ngl * per_unit_mb * (1 - expert_fraction) \
                + (layers - gpu_layers) * kv_per_layer_mb
    else:
        step = per_unit_mb + kv_per_layer_mb
        ngl = max(0, min(units, int(avail // step) if step > 0 else 0))
        gpu_layers = min(ngl, layers)
        est_vram = overhead + ngl * per_unit_mb + gpu_layers * kv_per_layer_mb
        est_ram = (units - ngl) * per_unit_mb + (layers - gpu_layers) * kv_per_layer_mb

    if ngl >= units and (not moe or n_cpu_moe == 0):
        warnings.append("整个模型（含 KV 与开销）放得进预算，全量上显卡。")
    elif ngl == 0:
        warnings.append("预算内放不下一层，全部走内存，速度会明显慢。")
    result.update({
        "offload_layers": ngl, "ngl": ngl, "n_cpu_moe": n_cpu_moe,
        "per_layer_mb": round(per_unit_mb, 1),
        "est_vram_mb": round(est_vram), "est_ram_mb": round(max(0.0, est_ram)),
        "kv_mb": round(min(ngl, layers) * kv_per_layer_mb),
    })
    llama_args = ["-ngl", str(ngl)]
    if moe and n_cpu_moe:
        llama_args += ["--n-cpu-moe", str(n_cpu_moe)]
    suggestion = {
        "suggested_vram_budget_mb": round(usable),
        "reserve_mb": reserve,
        "note": "该引擎有自己的分层策略，ModelHub 不改它的原生参数；"
                "把显存预算填到引擎配置里时参考 suggested_vram_budget_mb。",
    }
    result["args"] = {"llama.cpp": llama_args, "basalt": dict(suggestion),
                      "strata": dict(suggestion)}
    return result


def apply_llama_args(cmd: list[str], vram_plan: dict[str, Any]) -> list[str]:
    """Rewrite -ngl / --n-cpu-moe in a llama.cpp command from a plan.

    Existing flags (including --n-gpu-layers / --cpu-moe spellings) are
    replaced in place; missing ones are appended. A plan without an
    ``ngl`` (off / unknown VRAM / unknown size) returns the command
    unchanged.
    """
    ngl = vram_plan.get("ngl")
    if ngl is None:
        return list(cmd)
    out: list[str] = []
    skip_next = False
    seen_ngl = False
    for index, token in enumerate(cmd):
        if skip_next:
            skip_next = False
            continue
        if token in ("-ngl", "--n-gpu-layers"):
            if not seen_ngl:
                out += ["-ngl", str(ngl)]
                seen_ngl = True
            skip_next = index + 1 < len(cmd)
            continue
        if token.startswith(("-ngl=", "--n-gpu-layers=")):
            if not seen_ngl:
                out += ["-ngl", str(ngl)]
                seen_ngl = True
            continue
        if token in ("--n-cpu-moe", "--cpu-moe"):
            skip_next = index + 1 < len(cmd)
            continue
        if token.startswith(("--n-cpu-moe=", "--cpu-moe=")):
            continue
        out.append(token)
    if not seen_ngl:
        out += ["-ngl", str(ngl)]
    n_cpu_moe = vram_plan.get("n_cpu_moe")
    if n_cpu_moe:
        out += ["--n-cpu-moe", str(n_cpu_moe)]
    return out
