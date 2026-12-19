"""HTTP transport used by the resumable download subsystem."""
from __future__ import annotations
import time
import urllib.request
from typing import Any


def open_download(request, *, proxy: str = "", timeout: float = 30,
                  urlopen=urllib.request.urlopen, build_opener=urllib.request.build_opener):
    """Open a download request with the configured HTTP(S) proxy, if any."""
    proxy = str(proxy or "").strip()
    if proxy:
        opener = build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        return opener.open(request, timeout=timeout)
    return urlopen(request, timeout=timeout)


def test_proxy(proxy: str, *, mirror: str = "hf-mirror", timeout: float = 12,
               urlopen=urllib.request.urlopen, build_opener=urllib.request.build_opener,
               clock=time.time) -> dict[str, Any]:
    proxy = str(proxy or "").strip()
    base = "https://huggingface.co" if mirror == "official" else "https://hf-mirror.com"
    started = clock()
    try:
        request = urllib.request.Request(base + "/api/models?limit=1", headers={"User-Agent": "ModelHub/3.0"})
        response = open_download(request, proxy=proxy, timeout=timeout, urlopen=urlopen, build_opener=build_opener)
        try: response.read(64)
        finally: response.close()
        return {"ok": True, "ms": round((clock() - started) * 1000), "base": base, "proxy": proxy or "直连"}
    except Exception as exc:
        return {"ok": False, "error": f"测试失败：{exc}",
                "hint": "检查代理地址是否在线，或更换镜像源。", "base": base}
