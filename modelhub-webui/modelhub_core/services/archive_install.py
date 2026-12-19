"""Safe extraction helpers for downloaded engine and application archives."""
from __future__ import annotations

import os
import stat
import zipfile


def extract_zip_safely(archive: str, destination: str) -> None:
    """Extract a ZIP only when every member stays inside destination.

    Reject absolute paths, parent traversal, drive-qualified names, and symlink
    entries before writing any archive member.
    """
    root = os.path.abspath(destination)
    os.makedirs(root, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        members = bundle.infolist()
        for member in members:
            name = member.filename.replace("\\\\", "/")
            parts = name.split("/")
            if (not name or name.startswith("/") or
                    (len(name) >= 2 and name[1] == ":") or
                    any(part in ("..", "") for part in parts if part != "")):
                raise ValueError(f"不安全的 ZIP 成员路径：{member.filename}")
            mode = (member.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ValueError(f"ZIP 不允许包含符号链接：{member.filename}")
            target = os.path.abspath(os.path.join(root, *[p for p in parts if p]))
            if os.path.commonpath((root, target)) != root:
                raise ValueError(f"ZIP 成员越界：{member.filename}")
        bundle.extractall(root)
