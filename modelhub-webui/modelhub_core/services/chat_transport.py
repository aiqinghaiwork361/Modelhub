"""OpenAI-compatible local chat transport, including SSE streaming.

All runtime dependencies are injected so transport behavior can be tested without
starting a model server or importing the legacy application module.
"""
from __future__ import annotations
import json
import time
import urllib.request
from typing import Any, Callable


def _error(message: str, hint: str) -> dict[str, Any]:
    return {"ok": False, "error": message, "hint": hint}


def _messages(messages, system_prompt):
    if system_prompt and not any(m.get("role") == "system" for m in messages):
        return [{"role": "system", "content": system_prompt}] + list(messages)
    return list(messages)


def chat(messages, *, api_port, system_prompt="", temperature=0.7, max_tokens=1024,
         port_open: Callable[[int], bool], opener=urllib.request.urlopen,
         clock=time.time, error_factory=_error):
    if not port_open(api_port):
        return error_factory("模型还没就绪", f"先在模型页启动一个模型，等 {api_port} 就绪（首载约 1–4 分钟）再发消息。")
    messages = _messages(messages, system_prompt)
    try:
        with opener(f"http://127.0.0.1:{api_port}/v1/models", timeout=5) as response:
            model = json.load(response)["data"][0]["id"]
        body = json.dumps({"model": model, "messages": messages,
                           "temperature": temperature, "max_tokens": max_tokens}).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{api_port}/v1/chat/completions", data=body,
                                         headers={"Content-Type": "application/json"})
        started = clock()
        with opener(request, timeout=300) as response:
            payload = json.load(response)
        return {"ok": True, "model": model, "reply": payload["choices"][0]["message"]["content"],
                "usage": payload.get("usage"), "seconds": round(clock() - started, 1)}
    except Exception as exc:
        return error_factory(f"对话失败：{exc}", f"模型可能还在加载或刚崩了。去运行页看日志尾巴，确认 {api_port} 在线再重试。")


def chat_stream(messages, on_chunk, *, api_port, system_prompt="", temperature=0.7, max_tokens=1024,
                port_open: Callable[[int], bool], opener=urllib.request.urlopen,
                clock=time.time, error_factory=_error):
    if not port_open(api_port):
        return error_factory("模型还没就绪", f"先在模型页启动一个模型，等 {api_port} 就绪（首载约 1–4 分钟）再发消息。")
    messages = _messages(messages, system_prompt)
    try:
        with opener(f"http://127.0.0.1:{api_port}/v1/models", timeout=5) as response:
            model = json.load(response)["data"][0]["id"]
        body = json.dumps({"model": model, "messages": messages, "temperature": temperature,
                           "max_tokens": max_tokens, "stream": True}).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{api_port}/v1/chat/completions", data=body,
                                         headers={"Content-Type": "application/json"})
        started = clock(); full = []; usage = None; token_estimate = 0
        with opener(request, timeout=300) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"): continue
                data = line[5:].strip()
                if data == "[DONE]": break
                try: chunk = json.loads(data)
                except (ValueError, TypeError): continue
                try:
                    delta = chunk["choices"][0].get("delta", {})
                    piece = delta.get("content") or ""
                    if piece:
                        full.append(piece); token_estimate += max(1, len(piece) // 2)
                        on_chunk({"type": "token", "text": piece})
                except (KeyError, IndexError, TypeError): pass
                if chunk.get("usage"): usage = chunk["usage"]
        seconds = round(clock() - started, 1)
        on_chunk({"type": "done", "model": model, "reply": "".join(full), "seconds": seconds,
                  "usage": usage or {}, "tok_s": round(token_estimate / seconds, 1) if seconds > 0 and token_estimate else None})
        return {"ok": True}
    except Exception as exc:
        on_chunk({"type": "error", "error": str(exc),
                  "hint": f"模型可能还在加载或刚崩了。去运行页看日志尾巴，确认 {api_port} 在线再重试。"})
        return {"ok": False, "error": str(exc)}
