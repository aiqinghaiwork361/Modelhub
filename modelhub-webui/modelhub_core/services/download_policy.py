"""Server-side policy for jobs exposed through the public download API."""
from __future__ import annotations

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
    return {
        "kind": "download",
        "origin": "public_api",
        "repo": repo.strip(),
        "file": file.strip() if isinstance(file, str) else "",
        "quant": quant.strip(),
    }


def is_retryable_public_download_job(job: Any) -> bool:
    """Only retry ordinary HF repo jobs; persisted internal installer jobs stay private."""
    return (
        isinstance(job, dict)
        and job.get("kind") == "download"
        and _valid_repo(job.get("repo"))
    )
