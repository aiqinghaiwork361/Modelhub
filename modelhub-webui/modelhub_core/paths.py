"""Centralized filesystem paths for ModelHub."""
from __future__ import annotations

import os
from pathlib import Path


def source_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def data_dir() -> Path:
    override = os.environ.get("MODELHUB_DATA")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        return root / "ModelHub" / "data"
    root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return root / "modelhub"


def config_dir() -> Path:
    """User-writable configuration directory; never default to the install folder."""
    override = os.environ.get("MODELHUB_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return data_dir()


def ensure_data_dir() -> Path:
    path = data_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path
