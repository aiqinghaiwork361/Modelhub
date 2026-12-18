"""Constrained local Agent tools. No shell, network, or arbitrary Python execution."""
from __future__ import annotations
from pathlib import Path
from typing import Any

MAX_READ = 256 * 1024
MAX_WRITE = 256 * 1024

class ToolError(ValueError): pass

def _root(work_dir: str | Path) -> Path:
    root = Path(work_dir).expanduser().resolve(strict=True)
    if not root.is_dir(): raise ToolError("Agent workspace is not a directory")
    return root

def _target(root: Path, relative: str, *, must_exist: bool = False) -> Path:
    if not isinstance(relative, str) or not relative.strip(): raise ToolError("A relative path is required")
    candidate = Path(relative.replace("\\\\", "/"))
    if candidate.is_absolute() or any(part in ("..", "") for part in candidate.parts):
        raise ToolError("Path must be relative to the Agent workspace")
    raw = root / candidate
    # Reject symlinks at every existing component, including the final file.
    cursor = root
    for part in candidate.parts:
        cursor = cursor / part
        if cursor.is_symlink(): raise ToolError("Symbolic links are not allowed in the Agent workspace")
    resolved = raw.resolve(strict=must_exist)
    if resolved != root and root not in resolved.parents: raise ToolError("Path escapes the Agent workspace")
    return resolved

def execute(tool: str, arguments: dict[str, Any], *, work_dir: str | Path,
            approved: bool = False) -> dict[str, Any]:
    root = _root(work_dir)
    args = arguments if isinstance(arguments, dict) else {}
    if tool == "list_files":
        relative = str(args.get("path", "."))
        target = root if relative == "." else _target(root, relative, must_exist=True)
        if not target.is_dir(): raise ToolError("Path is not a directory")
        entries = sorted(({"name": p.name, "type": "directory" if p.is_dir() else "file"}
                          for p in target.iterdir()), key=lambda x: (x["type"] != "directory", x["name"].casefold()))[:500]
        return {"ok": True, "tool": tool, "entries": entries}
    if tool == "read_file":
        target = _target(root, str(args.get("path", "")), must_exist=True)
        if not target.is_file(): raise ToolError("Path is not a file")
        data = target.read_bytes()
        if len(data) > MAX_READ: raise ToolError("File exceeds the 256 KiB read limit")
        try: content = data.decode("utf-8")
        except UnicodeDecodeError as exc: raise ToolError("Only UTF-8 text files can be read") from exc
        return {"ok": True, "tool": tool, "path": target.relative_to(root).as_posix(), "content": content}
    if tool == "write_file":
        relative = str(args.get("path", "")); content = args.get("content")
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE:
            raise ToolError("Content must be UTF-8 text no larger than 256 KiB")
        target = _target(root, relative)
        if target.exists() and not target.is_file(): raise ToolError("Target is not a regular file")
        if not approved:
            return {"ok": True, "requires_approval": True, "tool": tool,
                    "path": relative, "bytes": len(content.encode("utf-8")),
                    "message": "Writing files requires explicit user approval"}
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-check after creating parents to defend against symlink insertion.
        target = _target(root, relative)
        temp = target.with_name(target.name + ".modelhub-tmp")
        try:
            with temp.open("x", encoding="utf-8", newline="\\n") as stream:
                stream.write(content); stream.flush()
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
        return {"ok": True, "tool": tool, "path": relative, "written": len(content.encode("utf-8"))}
    raise ToolError("Tool is not available")
