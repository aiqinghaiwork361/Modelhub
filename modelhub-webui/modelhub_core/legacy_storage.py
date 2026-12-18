"""Compatibility storage helpers for mutable legacy JSON state."""
from __future__ import annotations

from typing import Any


def read_primary_with_legacy_fallback(primary: Any, legacy: Any, name: str, default: Any) -> Any:
    """Read from the durable user-data store, falling back to the old install store.

    The legacy store is deliberately read-only. The caller's next save writes to
    the primary store, migrating data without deleting or overwriting the source.
    """
    missing = object()
    for store in (primary, legacy):
        try:
            value = store.read(name, missing)
            if value is not missing:
                return value
        except Exception:
            return default
    return default


def write_primary(primary: Any, name: str, value: Any) -> None:
    """Persist mutable state only in the durable user-data store."""
    primary.write(name, value)
