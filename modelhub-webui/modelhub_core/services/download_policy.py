"""Server-side policy for jobs exposed through the public download API."""
from __future__ import annotations

import math
import re
from typing import Any

_REPO_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")


def _valid_repo(value: Any) -> bool:
    return isinstance(value, str) and bool(_REPO_ID.fullmatch(value.strip()))


def _valid_repo_file(value: Any) -> bool:
    if value in (None, ""):
        return True
    if not isinstance(value, str) or len(value) > 512 or "\\" in value:
        return False
    if value.startswith("/") or any(ord(char) < 32 for char in value):
        return False
    return all(part not in ("", ".", "..") for part in value.split("/"))


def build_public_download_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a narrow HF-only job; never accept internal job kinds or caller paths/URLs."""
    if not isinstance(payload, dict):
        raise ValueError("下载请求格式无效")
    if payload.get("kind", "download") != "download":
        raise ValueError("公共下载接口只允许普通模型文件下载")
    if payload.get("url") or payload.get("dest"):
        raise ValueError("下载 URL 和落盘路径必须由 ModelHub 服务端生成")
    repo = payload.get("repo")
    file = payload.get("file", "")
    quant = payload.get("quant", "")
    if not _valid_repo(repo):
        raise ValueError("Hugging Face 仓库 ID 必须为 owner/repository")
    if not _valid_repo_file(file):
        raise ValueError("模型文件路径无效")
    if not isinstance(quant, str) or len(quant) > 64 or any(ord(char) < 32 for char in quant):
        raise ValueError("量化筛选参数无效")

    job = {
        "kind": "download",
        "origin": "public_api",
        "repo": repo.strip(),
        "file": file.strip() if isinstance(file, str) else "",
        "quant": quant.strip(),
        "register": payload.get("register", True),
    }
    if not isinstance(job["register"], bool):
        raise ValueError("模型自动登记选项无效")

    name = payload.get("name", "")
    if name:
        if not isinstance(name, str) or len(name) > 200 or any(ord(char) < 32 for char in name):
            raise ValueError("下载任务名称无效")
        job["name"] = name.strip()

    size_gb = payload.get("size_gb")
    if size_gb is not None:
        if isinstance(size_gb, bool):
            raise ValueError("模型大小无效")
        try:
            size_gb = float(size_gb)
        except (TypeError, ValueError):
            raise ValueError("模型大小无效") from None
        if not math.isfinite(size_gb) or not 0 < size_gb <= 100000:
            raise ValueError("模型大小超出允许范围")
        job["size_gb"] = size_gb

    meta = payload.get("meta")
    if meta is not None:
        if not isinstance(meta, dict):
            raise ValueError("模型元数据格式无效")
        meta_repo = meta.get("repo", repo)
        if meta_repo != repo:
            raise ValueError("模型元数据仓库与下载仓库不一致")
        meta_name = meta.get("name", name or repo)
        meta_id = meta.get("id", repo.replace("/", "-"))
        uncensored = meta.get("uncensored", False)
        if (not isinstance(meta_name, str) or len(meta_name) > 200
                or not isinstance(meta_id, str) or len(meta_id) > 160
                or not isinstance(uncensored, bool)):
            raise ValueError("模型元数据字段无效")
        job["meta"] = {
            "id": meta_id,
            "name": meta_name,
            "repo": repo,
            "uncensored": uncensored,
        }
    return job


def is_retryable_public_download_job(job: Any) -> bool:
    """Only retry ordinary HF repo jobs; persisted internal installer jobs stay private."""
    return (
        isinstance(job, dict)
        and job.get("kind") == "download"
        and _valid_repo(job.get("repo"))
    )


_PUBLIC_JOB_FIELDS = {
    "id", "name", "repo", "file", "status", "error", "added", "finished",
    "done", "total", "speed", "progress",
}


def public_download_job(job: Any) -> dict[str, Any]:
    """Return only UI-safe task fields; never expose URLs, paths, headers, or credentials."""
    if not isinstance(job, dict):
        return {}
    result = {key: value for key, value in job.items() if key in _PUBLIC_JOB_FIELDS}
    error = result.get("error")
    if error:
        safe_error = str(error)[:300]
        for key in ("token", "authorization", "password", "secret", "proxy"):
            secret = job.get(key)
            if isinstance(secret, str) and secret:
                safe_error = safe_error.replace(secret, "[REDACTED]")
        safe_error = re.sub(
            r"(?i)(token|access_token|api_key|password|authorization)=([^\&\s]+)",
            r"\1=[REDACTED]", safe_error,
        )
        result["error"] = safe_error
    return result
