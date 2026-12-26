"""Resumable, segmented download execution with injected application state."""
from __future__ import annotations

import os
import threading
import time
import urllib.request
from urllib.parse import urlparse
from typing import Any, Callable

from .settings import primary_model_dir


def run_download(job: dict[str, Any], *, resolve_url: Callable, settings: dict,
                 data_dir: str, open_url: Callable, job_status: Callable,
                 report: Callable, done: Callable, register_model: Callable,
                 clock=time.time, sleep=time.sleep, thread_factory=threading.Thread) -> bool:
    """Download to .part/.part.segN files and atomically publish only complete payloads."""
    url, token = resolve_url(job)
    job["url"], job["token"] = url, token
    dest = job.get("dest")
    if not dest:
        model_dir = primary_model_dir(settings) or data_dir
        dest = os.path.join(model_dir, os.path.basename(urlparse(url).path) or "model.gguf")
    job["dest"] = dest
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    part = dest + ".part"
    headers = {"User-Agent": "ModelHub/3.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    total, range_ok = 0, False
    try:
        req = urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"})
        with open_url(req, timeout=30) as response:
            content_range = response.headers.get("Content-Range", "")
            if response.status == 206 and "/" in content_range:
                total, range_ok = int(content_range.rsplit("/", 1)[1]), True
            else:
                total = int(response.headers.get("Content-Length", 0))
    except Exception:
        pass

    downloads = settings.get("downloads") or {}
    threads = max(1, min(16, int(downloads.get("threads", 8) or 8)))
    if not range_ok or total < 64 * 1024 * 1024 or threads == 1:
        resume = os.path.getsize(part) if os.path.exists(part) else 0
        request_headers = dict(headers)
        if resume:
            request_headers["Range"] = f"bytes={resume}-"
        req = urllib.request.Request(url, headers=request_headers)
        with open_url(req, timeout=30) as response:
            mode = "ab" if response.status == 206 else "wb"
            if mode == "wb":
                resume = 0
            total = int(response.headers.get("Content-Length", 0)) + resume
            done_bytes, last = resume, 0
            previous, previous_time = done_bytes, clock()
            with open(part, mode) as output:
                while True:
                    if job_status(job["id"]) in ("paused", "cancelled"):
                        return False
                    chunk = response.read(512 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
                    done_bytes += len(chunk)
                    now = clock()
                    if now - last > 1.5:
                        last = now
                        report(job["id"], done_bytes, total,
                               (done_bytes - previous) / max(0.1, now - previous_time))
                        previous, previous_time = done_bytes, now
        os.replace(part, dest)
        done(job, total)
        return True

    segment_size = (total + threads - 1) // threads
    segment_zero = part + ".seg0"
    if os.path.exists(part) and not os.path.exists(segment_zero):
        if os.path.getsize(part) <= segment_size:
            os.replace(part, segment_zero)

    errors: list[str] = []

    def worker(index: int) -> None:
        start = index * segment_size
        end = min(total, start + segment_size) - 1
        segment = f"{part}.seg{index}"
        for attempt in range(6):
            try:
                have = os.path.getsize(segment) if os.path.exists(segment) else 0
                if have >= end - start + 1:
                    return
                req_headers = {**headers, "Range": f"bytes={start + have}-{end}"}
                req = urllib.request.Request(url, headers=req_headers)
                with open_url(req, timeout=30) as response:
                    if response.status != 206:
                        raise RuntimeError(f"Range 不支持 status={response.status}")
                    with open(segment, "ab") as output:
                        while True:
                            if job_status(job["id"]) in ("paused", "cancelled"):
                                return
                            chunk = response.read(512 * 1024)
                            if not chunk:
                                break
                            output.write(chunk)
                if os.path.getsize(segment) >= end - start + 1:
                    return
            except Exception as exc:
                if job_status(job["id"]) in ("paused", "cancelled"):
                    return
                sleep(min(20, 2 ** attempt))
                if attempt == 5:
                    errors.append(str(exc))

    workers = [thread_factory(target=worker, args=(index,), daemon=True) for index in range(threads)]
    for worker_thread in workers:
        worker_thread.start()
    previous, previous_time = 0, clock()
    while any(worker_thread.is_alive() for worker_thread in workers):
        sleep(1.5)
        transferred = sum(
            os.path.getsize(f"{part}.seg{index}") if os.path.exists(f"{part}.seg{index}") else 0
            for index in range(threads)
        )
        now = clock()
        report(job["id"], transferred, total,
               (transferred - previous) / max(0.1, now - previous_time))
        previous, previous_time = transferred, now

    if job_status(job["id"]) in ("paused", "cancelled"):
        return False
    if errors:
        raise RuntimeError("分段下载失败：" + errors[0][:200])
    transferred = sum(os.path.getsize(f"{part}.seg{index}") for index in range(threads))
    if transferred != total:
        raise RuntimeError(f"下载不完整 {transferred}/{total}，点重试续传")

    temporary = dest + ".tmp"
    with open(temporary, "wb") as output:
        for index in range(threads):
            with open(f"{part}.seg{index}", "rb") as segment:
                while True:
                    chunk = segment.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
    os.replace(temporary, dest)
    for index in range(threads):
        try:
            os.remove(f"{part}.seg{index}")
        except OSError:
            pass
    done(job, total)
    return True
