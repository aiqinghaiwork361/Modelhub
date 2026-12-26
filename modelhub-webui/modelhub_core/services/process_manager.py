"""Lifecycle management for ModelHub-owned model processes."""
from __future__ import annotations

import os
import subprocess
import time
from typing import Any, Callable


class ProcessManager:
    """Owns model start/stop transitions while refusing to kill unknown listeners."""
    def __init__(self, *, state: dict[str, Any], models: list[dict[str, Any]],
                 settings: dict[str, Any], lock: Any, data_dir: str,
                 port_open: Callable[[int], bool], ext_running: Callable[[], Any],
                 port_pid: Callable[[int], int | None], live_running: Callable[[], Any],
                 hardware: Callable[[], dict], placement: Callable[[dict, dict], dict],
                 build_native_plan: Callable[..., Any], save: Callable[..., Any],
                 no_window: int = 0, process: Any = subprocess, clock=time.time,
                 sleep=time.sleep, error_factory: Callable = None):
        self.state, self.models, self.settings, self.lock = state, models, settings, lock
        self.data_dir, self.port_open, self.ext_running = data_dir, port_open, ext_running
        self.port_pid, self.live_running = port_pid, live_running
        self.hardware, self.placement = hardware, placement
        self.build_native_plan, self.save = build_native_plan, save
        self.no_window, self.process, self.clock, self.sleep = no_window, process, clock, sleep
        self.error = error_factory or (lambda message, hint: {"ok": False, "error": message, "hint": hint})

    def _wait_port_closed(self, port, timeout=15.0):
        """50ms 短间隔轮询端口释放（旧版 0.5s 一查，白等最多近半秒）。"""
        deadline = self.clock() + timeout
        while self.clock() < deadline:
            if not self.port_open(port):
                return True
            self.sleep(0.05)
        return not self.port_open(port)

    def _kill_tree(self, pid):
        try:
            return self.process.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                                    capture_output=True, text=True, timeout=10,
                                    creationflags=self.no_window)
        except Exception:
            return None

    def stop_locked(self):
        t0 = self.clock()
        pid = self.state.get("pid")
        if pid:
            self._kill_tree(pid)
        self.state.update(running=None, pid=None, since=None)
        self.save("state.json", self.state)
        self._wait_port_closed(self.settings.get("api_port", 8080))
        return round((self.clock() - t0) * 1000)

    def start_model(self, mid, switch=False, force=False):
        model = next((item for item in self.models if item["id"] == mid), None)
        if not model:
            return self.error("没找到这个模型", "刷新页面再试；模型清单在 models.json。")
        if not model.get("cmd"):
            return self.error("该模型不可一键启动", "定性未证实，确认后再在 models.json 里补启动命令。")
        if not os.path.exists(model["file"]):
            return self.error("模型文件缺失", f"检查 {model['file']} 是否还在，盘符或目录可能变了。")
        if not self.live_running() and not force:
            placement = self.placement(model, self.hardware())
            if placement["verdict"] in ("内存吃紧", "显存不够"):
                return {**self.error(f"现在启动很可能失败：{placement['verdict']}", placement["hint"]),
                        "verdict": placement["verdict"], "force_hint": "确认要试的话，点「仍然启动」。"}
        stop_ms = 0
        with self.lock:
            if self.state["running"] == mid:
                return {"ok": True, "pid": self.state["pid"], "already": True}
            if self.state["running"]:
                if not switch:
                    return self.error(f"已有模型在跑：{self.state['running']}",
                        "点「切换启动」会自动停掉它、释放显存再启动新模型。注意 Hermes 后端会短暂中断。")
                stop_ms = self.stop_locked()
            api_port = self.settings.get("api_port", 8080)
            if self.port_open(api_port):
                external = self.ext_running()
                if not external or not external.get("id"):
                    return self.error(f"{api_port} 已被未知服务占用",
                        "为保护现有 API 和网关，ModelHub 不会结束无法识别的进程。请在设置中更换模型 API 端口。")
                if switch:
                    pid = self.port_pid(api_port)
                    if pid:
                        t_kill = self.clock()
                        self._kill_tree(pid)
                        self._wait_port_closed(api_port)
                        stop_ms = round((self.clock() - t_kill) * 1000)
                    if self.port_open(api_port):
                        return self.error(f"{api_port} 仍被占用", "已识别的外部模型未能停止；没有启动新模型。")
                else:
                    return self.error(f"{api_port} 已被占用", "检测到外部模型。若要切换，请明确使用「切换启动」。")
            try:
                plan = self.build_native_plan(model, api_port=api_port,
                    context=int(self.settings.get("ctx", 131072)))
            except (TypeError, ValueError) as exc:
                return self.error(f"引擎启动参数校验失败：{exc}",
                    "请检查对应引擎的 models.json 配置；Basalt / Strata 专有参数不会自动改写。")
            os.makedirs(self.data_dir, exist_ok=True)
            log = open(os.path.join(self.data_dir, f"run-{mid}.log"), "ab")
            flags = (getattr(self.process, "CREATE_NO_WINDOW", 0) |
                     getattr(self.process, "CREATE_BREAKAWAY_FROM_JOB", 0))
            try:
                child = self.process.Popen(list(plan.argv), cwd=plan.cwd, stdout=log,
                    stderr=self.process.STDOUT, stdin=self.process.DEVNULL, creationflags=flags)
            except OSError:
                flags = getattr(self.process, "CREATE_NO_WINDOW", 0)
                try:
                    child = self.process.Popen(list(plan.argv), cwd=model.get("cwd"), stdout=log,
                        stderr=self.process.STDOUT, stdin=self.process.DEVNULL, creationflags=flags)
                except Exception as exc:
                    log.close()
                    return self.error(f"启动失败：{exc}", "多半是引擎路径变了。去设置页核对引擎路径，或看运行页日志。")
            except Exception as exc:
                log.close()
                return self.error(f"启动失败：{exc}", "多半是引擎路径变了。去设置页核对引擎路径，或看运行页日志。")
            self.state.update(running=mid, pid=child.pid, since=self.clock(), last=mid)
            self.save("state.json", self.state)
        return {"ok": True, "pid": child.pid, "stop_ms": stop_ms}

    def stop_model(self):
        with self.lock:
            if not self.state.get("pid") and not self.state.get("running"):
                external = self.ext_running()
                port = self.settings.get("api_port", 8080)
                pid = self.port_pid(port)
                if not pid:
                    return self.error("没有运行中的模型", "不用停，直接选模型启动即可。")
                if not external or not external.get("id"):
                    return self.error("接口被未知服务占用",
                        "为保护现有 API 和网关，ModelHub 不会结束无法识别的进程。")
                result = self._kill_tree(pid)
                if not result or result.returncode != 0:
                    return self.error("外部模型停止失败", (result.stderr if result else "") or "进程未能结束，现有服务状态保持不变。")
                self.state.update(running=None, pid=None, since=None, last=external["id"])
                self.save("state.json", self.state)
                self._wait_port_closed(port)
                name = next((item["name"] for item in self.models if item["id"] == external["id"]), None)
                return {"ok": True, "external": True,
                        "name": name or external.get("model") or external["id"]}
            self.stop_locked()
        return {"ok": True}
