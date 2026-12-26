"""Legacy chat-session operations, isolated from HTTP and model transport."""
from __future__ import annotations
from typing import Any, Callable
import time


class ChatSessionService:
    def __init__(self, load: Callable[[], dict[str, Any]], save: Callable[[dict[str, Any]], None]):
        self._load = load
        self._save = save

    def load(self): return self._load()
    def save(self, value): self._save(value)

    def mutate(self, op):
        value = self.load()
        action = op.get("op")
        if action == "new":
            sessions = value.setdefault("sessions", [])
            sessions.append({"id": "s" + str(int(time.time()*1000)), "name": f"会话 {len(sessions)+1}", "msgs": []})
        elif action == "delete":
            sid = op.get("id")
            value["sessions"] = [item for item in value.get("sessions", []) if item.get("id") != sid] or [{"id":"s0","name":"会话 1","msgs":[]}]
        elif action == "rename":
            for item in value.get("sessions", []):
                if item.get("id") == op.get("id"): item["name"] = str(op.get("name", "会话"))[:40]
        elif action == "clear":
            for item in value.get("sessions", []):
                if item.get("id") == op.get("id"): item["msgs"] = []
        else: raise ValueError("Unknown chat session operation")
        self.save(value)
        return {"ok": True, "sessions": value["sessions"]}

    def append(self, sid, msg):
        value = self.load()
        for item in value.get("sessions", []):
            if item.get("id") == sid:
                item.setdefault("msgs", []).append(msg)
                if len(item["msgs"]) > 400: item["msgs"] = item["msgs"][-400:]
        self.save(value)
        return {"ok": True}

    def edit(self, sid, idx, content):
        value = self.load()
        for item in value.get("sessions", []):
            messages = item.get("msgs", [])
            if item.get("id") == sid and 0 <= idx < len(messages):
                messages[idx]["content"] = str(content)[:20000]
                if messages[idx].get("role") == "assistant": messages[idx].pop("model", None)
        self.save(value)
        return {"ok": True}

    def delete_message(self, sid, idx):
        value = self.load()
        for item in value.get("sessions", []):
            messages = item.get("msgs", [])
            if item.get("id") == sid and 0 <= idx < len(messages): messages.pop(idx)
        self.save(value)
        return {"ok": True}

    def regenerate(self, sid, idx):
        value = self.load()
        context = []
        for item in value.get("sessions", []):
            messages = item.get("msgs", [])
            if item.get("id") == sid:
                # The UI passes the selected assistant message index. Keep the
                # conversation through the preceding user prompt, then discard
                # the selected response and anything after it before regeneration.
                context = messages[:idx]
                cut = idx
                if 0 < idx <= len(messages) and messages[idx - 1].get("role") == "assistant":
                    cut = idx - 1
                item["msgs"] = messages[:cut]
        self.save(value)
        return {"ok": True, "context": context}
