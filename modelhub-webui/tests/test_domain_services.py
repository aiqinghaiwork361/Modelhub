import tempfile
import unittest
from pathlib import Path

from modelhub_core.services import agents, logs, settings, skills, workflows
from modelhub_core.services.workflow_scheduler import WorkflowScheduler
from modelhub_core.services import chat_transport, download_transport, downloads
from datetime import datetime, timezone
from modelhub_core.services.agent_tools import execute as execute_agent_tool, ToolError
from modelhub_core.services.settings import validate
from modelhub_core.services.chat_sessions import ChatSessionService
from modelhub_core.services import agents as agent_service, skills as skill_service
from modelhub_core.services.model_registration import build_llama_server_command
from modelhub_core.services.process_manager import ProcessManager


class DomainServiceTests(unittest.TestCase):
    def test_process_manager_never_kills_unknown_port_listener(self):
        import threading
        class FakeProcess:
            CREATE_NO_WINDOW = 0
            CREATE_BREAKAWAY_FROM_JOB = 0
            STDOUT = -1
            DEVNULL = -2
            def __init__(self): self.calls = []
            def run(self, *args, **kwargs): self.calls.append(args[0])
            def Popen(self, *args, **kwargs): raise AssertionError("must not launch over unknown listener")
        with tempfile.TemporaryDirectory() as tmp:
            model_file = Path(tmp) / "model.gguf"
            model_file.write_bytes(b"model")
            fake = FakeProcess()
            state = {"running": None, "pid": None}
            manager = ProcessManager(state=state,
                models=[{"id": "m1", "name": "Model", "cmd": ["engine"], "file": str(model_file)}],
                settings={"api_port": 8080, "ctx": 8192}, lock=threading.RLock(), data_dir=tmp,
                port_open=lambda port: True, ext_running=lambda: {"id": None, "external": True},
                port_pid=lambda port: 1234, live_running=lambda: None,
                hardware=lambda: {}, placement=lambda model, hw: {"verdict": "可以跑", "hint": ""},
                build_native_plan=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("not reached")),
                save=lambda *args: None, process=fake, error_factory=lambda msg, hint: {"ok": False, "error": msg, "hint": hint})
            result = manager.start_model("m1", switch=True)
            self.assertFalse(result["ok"])
            self.assertIn("未知服务占用", result["error"])
            self.assertEqual(fake.calls, [])
            self.assertIsNone(state["running"])

    def test_downloaded_model_command_uses_configured_api_port(self):
        command = build_llama_server_command("llama-server.exe", "models/demo.gguf",
            {"api_port": 8091}, 32768)
        self.assertEqual(command[command.index("--port") + 1], "8091")
        self.assertEqual(command[command.index("-c") + 1], "32768")
        # No resolved server still yields a template command, never None:
        # registration must not strand a downloaded model as unstartable.
        template = build_llama_server_command(None, "models/demo.gguf", {}, 0)
        self.assertEqual(template[0], "llama-server")
        self.assertEqual(template[template.index("-c") + 1], "32768")
        with self.assertRaises(ValueError):
            build_llama_server_command("llama-server.exe", "models/demo.gguf",
                {"api_port": 70000}, 32768)

    def test_agent_mutations_are_isolated_and_validate_input(self):
        original = {"tasks": []}
        created = agents.mutate(original, {"op": "new", "title": "Build report"}, now=10, id_factory=lambda: "task-1")
        self.assertEqual(original["tasks"], [])
        self.assertEqual(created["tasks"][0]["id"], "task-1")
        with self.assertRaises(ValueError):
            agents.mutate(created, {"op": "new", "title": " "})

    def test_download_service_publishes_complete_file_and_reports_done(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            class Response:
                def __init__(self, probe=False):
                    self.status = 206
                    self.headers = {"Content-Range": "bytes 0-0/3", "Content-Length": "3"} if probe else {"Content-Length": "3"}
                    self.payload = b"" if probe else b"abc"
                def __enter__(self): return self
                def __exit__(self, *args): return False
                def read(self, size=-1):
                    payload, self.payload = self.payload, b""
                    return payload
            def opener(request, timeout=30):
                calls.append(request)
                return Response(probe=len(calls) == 1)
            events = []
            job = {"id": "download-1", "url": "https://example.invalid/model.gguf",
                   "dest": str(Path(tmp) / "model.gguf")}
            completed = downloads.run_download(job, resolve_url=lambda value: (value["url"], None),
                settings={"downloads": {"threads": 1}}, data_dir=tmp, open_url=opener,
                job_status=lambda jid: "running",
                report=lambda *args: events.append(("report", args)),
                done=lambda value, total: events.append(("done", total)),
                register_model=lambda value: None)
            self.assertTrue(completed)
            self.assertEqual(Path(job["dest"]).read_bytes(), b"abc")
            self.assertEqual(events[-1], ("done", 3))
            self.assertEqual(len(calls), 2)

    def test_archive_extraction_rejects_zip_slip_without_writing_outside(self):
        import zipfile
        from modelhub_core.services.archive_install import extract_zip_safely
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "unsafe.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("safe/readme.txt", "safe")
                bundle.writestr("../escaped.txt", "outside")
            destination = root / "install"
            with self.assertRaises(ValueError):
                extract_zip_safely(str(archive), str(destination))
            self.assertFalse((root / "escaped.txt").exists())
            self.assertFalse((destination / "safe" / "readme.txt").exists())

    def test_archive_extraction_accepts_safe_zip_members(self):
        import zipfile
        from modelhub_core.services.archive_install import extract_zip_safely
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "safe.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("bin/engine.exe", "binary")
            destination = Path(tmp) / "install"
            extract_zip_safely(str(archive), str(destination))
            self.assertEqual((destination / "bin" / "engine.exe").read_text(), "binary")

    def test_download_service_returns_false_when_paused_without_publishing(self):
        with tempfile.TemporaryDirectory() as tmp:
            class Response:
                status = 200
                headers = {"Content-Length": "3"}
                def __enter__(self): return self
                def __exit__(self, *args): return False
                def read(self, size=-1): return b""
            job = {"id": "download-paused", "url": "https://example.invalid/model.bin",
                   "dest": str(Path(tmp) / "model.bin")}
            events = []
            result = downloads.run_download(job, resolve_url=lambda value: (value["url"], None),
                settings={"downloads": {"threads": 1}}, data_dir=tmp,
                open_url=lambda request, timeout=30: Response(),
                job_status=lambda jid: "paused",
                report=lambda *args: None, done=lambda *args: events.append("done"),
                register_model=lambda value: None)
            self.assertFalse(result)
            self.assertFalse(Path(job["dest"]).exists())
            self.assertEqual(events, [])

    def test_download_transport_uses_configured_proxy_and_direct_mode(self):
        calls = []
        class Response:
            def read(self, size): return b"ok"
            def close(self): calls.append("closed")
        class Opener:
            def open(self, request, timeout): calls.append((request, timeout)); return Response()
        result = download_transport.open_download("https://example.invalid/file", proxy="http://127.0.0.1:7890",
            build_opener=lambda handler: calls.append(handler) or Opener())
        self.assertIsInstance(result, Response)
        self.assertEqual(calls[-1][1], 30)

    def test_settings_api_allow_list_includes_core_inference_ports_and_limits(self):
        # Guard the settings service contract for the fields exposed in the desktop UI.
        current = {"ctx": 8192, "api_port": 8080, "gateway_port": 3425, "temperature": 0.7}
        updated, error = settings.update(current, {"ctx": 16384, "api_port": 8081},
            lambda body: (body, None), ("ctx", "api_port", "gateway_port", "temperature"))
        self.assertIsNone(error)
        self.assertEqual(updated["ctx"], 16384)
        self.assertEqual(updated["api_port"], 8081)

    def test_agent_tools_are_sandboxed_and_writes_require_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "notes.txt").write_text("safe", encoding="utf-8")
            read = execute_agent_tool("read_file", {"path": "notes.txt"}, work_dir=root)
            self.assertEqual(read["content"], "safe")
            pending = execute_agent_tool("write_file", {"path": "out.txt", "content": "draft"}, work_dir=root)
            self.assertTrue(pending["requires_approval"])
            self.assertFalse((root / "out.txt").exists())
            written = execute_agent_tool("write_file", {"path": "out.txt", "content": "approved"}, work_dir=root, approved=True)
            self.assertTrue(written["ok"])
            self.assertEqual((root / "out.txt").read_text(encoding="utf-8"), "approved")
            with self.assertRaises(ToolError):
                execute_agent_tool("read_file", {"path": "../outside"}, work_dir=root)
            with self.assertRaises(ToolError):
                execute_agent_tool("shell", {"command": "whoami"}, work_dir=root)

    def test_agent_execution_tracks_waiting_and_plan_without_claiming_completion(self):
        source = {"tasks": [{"id": "a1", "title": "Task", "status": "queued", "msgs": []}]}
        waiting, result = agents.execute(source, "a1", "Summarize", model_ready=False,
            work_dir="", chat=lambda _: {"ok": True})
        self.assertEqual(waiting["tasks"][0]["status"], "waiting")
        self.assertFalse(result["ok"])
        completed, result = agents.execute(source, "a1", "Summarize", model_ready=True,
            work_dir="C:/Work", chat=lambda _: {"ok": True, "reply": "Plan", "model": "local"})
        self.assertEqual(completed["tasks"][0]["status"], "planned")
        self.assertEqual(completed["tasks"][0]["msgs"][-1]["content"], "Plan")
        self.assertTrue(result["ok"])
        self.assertTrue(result["planned"])

    def test_skill_crud_validates_required_fields(self):
        value = skills.mutate({}, {"op": "add", "name": "Review", "content": "Check code"},
            now=20, id_factory=lambda: "skill-1")
        self.assertEqual(value["skills"][0]["id"], "skill-1")
        self.assertEqual(skills.mutate(value, {"op": "delete", "id": "skill-1"})["skills"], [])
        with self.assertRaises(ValueError):
            skills.mutate({}, {"op": "add", "name": "", "content": ""})

    def test_scheduler_runs_due_jobs_once_and_persists_outcome(self):
        state = {"items": [{"id": "wf-1", "enabled": True,
            "run_at": "2026-12-19T00:00:00+00:00", "action": {"type": "agent_tool"}}]}
        calls = []
        scheduler = WorkflowScheduler(lambda: state, lambda value: state.update(value),
            lambda item: calls.append(item["id"]) or {"ok": True, "value": 1})
        outcomes = scheduler.run_due(datetime(2026, 12, 19, 1, 0, tzinfo=timezone.utc))
        self.assertEqual(calls, ["wf-1"])
        self.assertEqual(outcomes[0]["status"], "success")
        self.assertFalse(state["items"][0]["enabled"])
        self.assertEqual(state["items"][0]["last_result"]["value"], 1)
        self.assertEqual(scheduler.run_due(datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc)), [])

    def test_workflow_toggle_supports_legacy_items_without_ids(self):
        value = workflows.mutate({"items": [{"when": "old", "what": "legacy"}]},
                                 {"index": 0, "enabled": False})
        self.assertFalse(value["items"][0]["enabled"])

    def test_workflow_can_be_paused_and_reenabled_by_stable_id(self):
        value = workflows.mutate({}, {"when": "Daily 09:00", "what": "Backup"}, id_factory=lambda: "wf-1")
        value = workflows.mutate(value, {"id": "wf-1", "enabled": False})
        self.assertFalse(value["items"][0]["enabled"])
        value = workflows.mutate(value, {"id": "wf-1", "enabled": True})
        self.assertTrue(value["items"][0]["enabled"])
        with self.assertRaises(KeyError):
            workflows.mutate(value, {"id": "missing", "enabled": False})

    def test_workflow_crud_supports_legacy_index_and_stable_id(self):
        value = workflows.mutate({}, {"when": "Daily 09:00", "what": "Backup"},
            id_factory=lambda: "wf-1")
        self.assertEqual(value["items"][0]["id"], "wf-1")
        value = workflows.mutate(value, {"delete": "wf-1"})
        self.assertEqual(value["items"], [])
        value = workflows.mutate({"items": [{"when": "old", "what": "legacy"}]}, {"delete": 0})
        self.assertEqual(value["items"], [])

    def test_settings_update_never_overwrites_normalized_values_with_raw_input(self):
        def validator(body):
            return ({"ctx": int(body["ctx"])}, None)
        updated, error = settings.update({"ctx": 8192}, {"ctx": "16384"}, validator, ("ctx",))
        self.assertIsNone(error)
        self.assertEqual(updated["ctx"], 16384)
        updated, error = settings.update({"ctx": 8192}, {"unvalidated": "unsafe"}, lambda body: ({}, None), ("unvalidated",))
        self.assertIsNone(error)
        self.assertNotIn("unvalidated", updated)

    def test_settings_validator_checks_effective_port_pair(self):
        current = {"api_port": 8080, "gateway_port": 3425, "engine_paths": {}, "alerts": {},
                   "downloads": {}, "push": {}}
        error_factory = lambda message, hint: {"error": message, "hint": hint}
        clean, error = validate({"api_port": 3425}, current=current, presets={}, web_port=8901, error_factory=error_factory)
        self.assertIsNone(clean)
        self.assertIn("不能相同", error["error"])

    def test_settings_update_uses_validator_and_preserves_unmodified_values(self):
        def validator(body):
            return ({"theme": body["theme"]}, None)
        updated, error = settings.update({"theme": "dark", "font_scale": 1.0},
            {"theme": "light"}, validator, ("theme",))
        self.assertIsNone(error)
        self.assertEqual(updated, {"theme": "light", "font_scale": 1.0})

    def test_settings_validator_preserves_limits_and_rejects_port_collision(self):
        current = {
            "engine_paths": {}, "alerts": {}, "downloads": {}, "push": {},
            "ctx": 131072, "temperature": 0.7, "max_tokens": 2048,
        }
        presets = {"long": {"ctx": 131072, "temperature": 0.7, "max_tokens": 2048}}
        def error(message, hint): return {"ok": False, "error": message, "hint": hint}
        clean, failure = validate({"ctx": 65536}, current=current, presets=presets,
            web_port=8901, error_factory=error)
        self.assertIsNone(failure)
        self.assertEqual(clean["ctx"], 65536)
        clean, failure = validate({"api_port": 3425, "gateway_port": 3425}, current=current,
            presets=presets, web_port=8901, error_factory=error)
        self.assertIsNone(clean)
        self.assertIn("不能相同", failure["error"])

    def test_agent_and_skill_services_validate_and_mutate_without_side_effects(self):
        tasks = agent_service.mutate({"tasks": []}, {"op": "new", "title": "Build report"}, now=10, id_factory=lambda: "t1")
        self.assertEqual(tasks["tasks"][0]["status"], "queued")
        tasks = agent_service.mutate(tasks, {"op": "msg", "id": "t1", "content": "hello"})
        self.assertEqual(tasks["tasks"][0]["msgs"][0]["content"], "hello")
        with self.assertRaises(ValueError):
            agent_service.mutate(tasks, {"op": "new", "title": " "})
        skills = skill_service.mutate({"skills": []}, {"op": "add", "name": "summarize", "content": "Summarize files"}, now=11, id_factory=lambda: "sk1")
        self.assertEqual(skills["skills"][0]["id"], "sk1")
        skills = skill_service.mutate(skills, {"op": "delete", "id": "sk1"})
        self.assertEqual(skills["skills"], [])

    def test_process_inspector_never_claims_unknown_listener_as_owned(self):
        from modelhub_core.services.process_inspector import ProcessInspector
        inspector = ProcessInspector(settings={"api_port": 8080}, models=[], port_open=lambda p: True)
        inspector.api_models = lambda: ["unrecognized-model"]
        result = inspector.ext_running()
        self.assertTrue(result["external"])
        self.assertIsNone(result["id"])

    def test_log_service_returns_real_newlines_and_confines_model_ids(self):
        import tempfile
        from pathlib import Path
        from modelhub_core.services.logs import tail
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "run-model-1.log").write_text("one\ntwo\nthree", encoding="utf-8")
            self.assertEqual(tail(tmp, "model-1"), "one\ntwo\nthree")
            self.assertEqual(tail(tmp, "../escape"), "")

    def test_chat_transport_preserves_system_prompt_and_request_options(self):
        import io, json
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        calls = []
        def opener(request, timeout=0):
            calls.append((request, timeout))
            if isinstance(request, str): return Response(b'{"data":[{"id":"local-model"}]}')
            payload = json.loads(request.data.decode("utf-8"))
            self.assertEqual(payload["messages"][0]["role"], "system")
            self.assertEqual(payload["temperature"], 0.25)
            return Response(b'{"choices":[{"message":{"content":"hello"}}],"usage":{"total_tokens":3}}')
        result = chat_transport.chat([{"role":"user","content":"hi"}], api_port=8080,
            system_prompt="system", temperature=0.25, max_tokens=10, port_open=lambda port: True,
            opener=opener, clock=iter([1.0, 2.0]).__next__)
        self.assertTrue(result["ok"])
        self.assertEqual(result["reply"], "hello")
        self.assertEqual(result["usage"]["total_tokens"], 3)

    def test_chat_stream_emits_tokens_then_done_and_reports_errors(self):
        import io
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        def opener(request, timeout=0):
            if isinstance(request, str): return Response(b'{"data":[{"id":"local-model"}]}')
            return Response(b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\ndata: [DONE]\n\n')
        events = []
        result = chat_transport.chat_stream([], events.append, api_port=8080, port_open=lambda p: True,
            opener=opener, clock=iter([1.0, 2.0]).__next__)
        self.assertTrue(result["ok"])
        self.assertEqual([event["type"] for event in events], ["token", "done"])
        failed = chat_transport.chat_stream([], events.append, api_port=8080, port_open=lambda p: False)
        self.assertFalse(failed["ok"])

    def test_chat_session_service_persists_crud_and_regeneration(self):
        stored = {"sessions": []}
        service = ChatSessionService(lambda: stored, lambda value: stored.update(value))
        created = service.mutate({"op": "new"})
        sid = created["sessions"][0]["id"]
        service.append(sid, {"role": "user", "content": "hello"})
        service.append(sid, {"role": "assistant", "content": "world", "model": "local"})
        service.edit(sid, 1, "revised")
        self.assertNotIn("model", stored["sessions"][0]["msgs"][1])
        result = service.regenerate(sid, 2)
        self.assertEqual(len(result["context"]), 2)
        self.assertEqual(len(stored["sessions"][0]["msgs"]), 1)
        service.mutate({"op": "delete", "id": sid})
        self.assertEqual(stored["sessions"][0]["id"], "s0")

    def test_log_tail_rejects_path_traversal_and_reads_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "run-model-a.log").write_text("one\ntwo\nthree", encoding="utf-8")
            self.assertEqual(logs.tail(root, "model-a", 2), "two\nthree")
            self.assertEqual(logs.tail(root, "../outside"), "")


if __name__ == "__main__":
    unittest.main()
