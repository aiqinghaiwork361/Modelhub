"""Static regression checks for the ModelHub P0 security hotfix.

Run from the repository root:
    python -m unittest discover -s webui/tests/security -v

These checks validate source-level guardrails and Python syntax. They do not
replace runtime tests on supported Windows/Tauri environments.
"""
import ast
import unittest
from pathlib import Path


APP = Path(__file__).resolve().parents[2] / "app.py"


class SecurityHotfixSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = APP.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source, filename=str(APP))
        cls.functions = {
            node.name: node for node in cls.tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        cls.handler = next(
            node for node in cls.tree.body
            if isinstance(node, ast.ClassDef) and node.name == "H"
        )
        cls.methods = {
            node.name: node for node in cls.handler.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }

    def function_text(self, name):
        return ast.get_source_segment(self.source, self.functions[name])

    def method_text(self, name):
        return ast.get_source_segment(self.source, self.methods[name])

    def test_app_is_valid_python(self):
        self.assertIsNotNone(self.tree)

    def test_server_defaults_to_loopback(self):
        self.assertIn('SERVER_HOST = "127.0.0.1"', self.source)
        self.assertIn("ThreadingHTTPServer((SERVER_HOST, PORT), H)", self.source)

    def test_api_auth_checks_token_host_and_origin(self):
        auth = self.method_text("_require_api_auth")
        self.assertIn("_host_allowed", auth)
        self.assertIn("secrets.compare_digest", auth)
        self.assertIn("Origin", auth)
        self.assertIn("Sec-Fetch-Site", auth)
        self.assertIn("X-ModelHub-Token", auth)
        self.assertIn('key == "mh_auth"', auth)

    def test_api_routes_require_authentication(self):
        self.assertIn('u.path.startswith("/api/") and not self._require_api_auth()', self.method_text("do_GET"))
        self.assertIn("if not self._require_api_auth(): return", self.method_text("do_POST"))

    def test_engine_health_probes_reject_public_hosts_and_redirects(self):
        policy = self.function_text("_health_url_allowed")
        probe = self.function_text("http_ok")
        self.assertIn('("http", "https")', policy)
        self.assertIn("ipaddress.ip_address", policy)
        self.assertIn("ip.is_private", policy)
        self.assertIn("ip.is_loopback", policy)
        self.assertIn("class _NoHealthRedirect", self.source)
        self.assertIn("_NoHealthRedirect", probe)
        self.assertIn("_health_url_allowed(url)", probe)

    def test_agent_path_checks_resolved_symlink_targets(self):
        inside = self.function_text("_agent_is_inside")
        path = self.function_text("_agent_path")
        self.assertGreaterEqual(inside.count("os.path.realpath"), 2)
        self.assertIn("os.path.realpath", path)

    def test_post_body_has_a_hard_size_limit(self):
        self.assertIn("MAX_REQUEST_BODY = 2 * 1024 * 1024", self.source)
        post = self.method_text("do_POST")
        self.assertIn("n > MAX_REQUEST_BODY", post)
        self.assertIn("self.send_response(413)", post)
        self.assertIn("self.send_response(400)", post)

    def test_agent_does_not_trust_client_permission(self):
        agent = self.function_text("agent_run")
        tool = self.function_text("_agent_tool")
        self.assertIn("allow_cmd = False", agent)
        self.assertIn("命令执行功能已因安全加固暂时禁用", tool)
        self.assertNotIn("shell=True", tool)

    def test_public_download_dto_rejects_privileged_jobs(self):
        add = self.function_text("dl_add")
        self.assertIn("allowed =", add)
        self.assertIn('body.get("kind", "download") != "download"', add)
        self.assertIn('"origin": "public_hf"', add)
        self.assertIn("def _dl_enqueue", self.source)

    def test_public_retry_cannot_replay_internal_jobs(self):
        retry = self.function_text("dl_retry")
        self.assertIn('job.get("origin") != "public_hf"', retry)
        self.assertIn('job.get("kind") != "download"', retry)

    def test_all_archive_extraction_uses_safe_member_validation(self):
        extractor = self.function_text("_safe_extract_zip")
        self.assertIn('any(p == ".." for p in parts)', extractor)
        self.assertIn('stat.S_ISLNK(mode)', extractor)
        self.assertIn('max_entries', extractor)
        self.assertIn('max_total', extractor)
        self.assertIn('max_member', extractor)
        self.assertNotIn(".extractall(", self.source)
        self.assertIn("_safe_extract_zip(z, eng_dir)", self.function_text("run_engine_install"))
        self.assertIn("_safe_extract_zip(z, target + \".unpack\")", self.function_text("run_engine_update"))
        self.assertIn("_safe_extract_zip(z, dest)", self.function_text("run_comfyui_install"))

    def test_unsafe_zip_errors_are_not_silently_accepted(self):
        install = self.function_text("run_engine_install")
        comfy = self.function_text("run_comfyui_install")
        update = self.function_text("run_engine_update")
        self.assertIn("except zipfile.BadZipFile", install)
        self.assertEqual(install.count("except Exception"), 1)  # cleanup only; extraction errors propagate
        self.assertEqual(comfy.count("except Exception"), 1)  # cleanup only; extraction errors propagate
        self.assertIn('shutil.rmtree(target + ".unpack"', update)

    def test_download_urls_and_every_redirect_are_public_https(self):
        policy = self.function_text("_validate_public_http_url")
        opener = self.function_text("urlopen_dl")
        self.assertIn('p.scheme.lower() != "https"', policy)
        self.assertIn("_resolve_public_addresses", policy)
        self.assertIn("socket.getaddrinfo", self.function_text("_resolve_public_addresses"))
        self.assertIn("_resolve_public_addresses(host, port or 443)", policy)
        self.assertIn("any(not a.is_global for a in addresses)", self.function_text("_resolve_public_addresses"))
        self.assertIn("class _SafeRedirectHandler", self.source)
        self.assertIn("_validate_public_http_url(newurl)", self.source)
        self.assertIn("拒绝 HTTPS 降级重定向", self.source)
        self.assertIn("_validate_public_http_url(url)", opener)
        self.assertIn("_safe_http_opener", opener)
        self.assertIn("class _PinnedHTTPSConnection", self.source)
        self.assertIn("pinned_ips=ips", self.source)
        self.assertIn("socket.create_connection((ip, self.port)", self.source)
        self.assertIn("def urlopen_public", self.source)
        self.assertIn("urlopen_public(req", self.function_text("push_send"))
        self.assertIn("_validate_public_http_url(p[key])", self.function_text("validate_settings"))

    def test_hf_github_and_proxy_endpoints_use_validated_transport(self):
        hf = self.function_text("hf_repo_files")
        github = self.function_text("gh_get_json")
        proxy = self.function_text("_validate_proxy_url")
        self.assertIn("_validate_public_http_url(base)", hf)
        self.assertIn("Authorization", hf)
        self.assertIn("urlopen_dl(req", hf)
        self.assertIn('allowed_hosts={"api.github.com"}', github)
        self.assertIn("_safe_http_opener", github)
        self.assertIn("_validate_public_http_url(prefix)", self.function_text("_gh_prefix"))
        self.assertIn("_validate_public_http_url(user.rstrip", self.function_text("hf_base"))
        self.assertIn("re.fullmatch", self.function_text("engine_latest_release"))
        self.assertIn('p.scheme not in ("http", "https")', proxy)
        self.assertIn("_validate_proxy_url", self.function_text("_safe_http_opener"))
        self.assertIn("_validate_public_http_url(clean[k]", self.function_text("validate_settings"))

    def test_model_import_delete_and_explorer_paths_are_confined(self):
        importer = self.function_text("import_gguf")
        remover = self.function_text("remove_model")
        explorer = self.function_text("open_in_explorer")
        self.assertIn("os.path.realpath", importer)
        self.assertIn("os.path.isfile", importer)
        self.assertIn("_model_path_within(model_file, _model_managed_roots())", remover)
        self.assertIn("not os.path.islink(model_file)", remover)
        self.assertIn("_registered_model_path(path)", explorer)
        self.assertIn("_model_path_within(path, allowed_roots)", explorer)

    def test_json_persistence_is_atomic_backed_up_and_serialized(self):
        writer = self.function_text("_atomic_json_write")
        reader = self.function_text("_read_json_file")
        self.assertIn("os.fsync", writer)
        self.assertIn("os.replace(tmp, path)", writer)
        self.assertIn('bak = path + ".bak"', writer)
        self.assertIn("os.replace(tmp, path)", reader)
        self.assertIn('backup = path + ".bak"', reader)
        self.assertIn("_atomic_json_write", self.function_text("save"))
        self.assertIn("_atomic_json_write", self.function_text("save_data"))
        self.assertIn("_json_file_lock(path)", writer)
        for name in ("chat_sessions", "chat_append", "chat_edit", "chat_del", "chat_regenerate"):
            self.assertIn(f'@_serialize_json_file("chats.json", data=True)\ndef {name}(', self.source)
        for name in ("import_gguf", "remove_model", "register_downloaded_model"):
            self.assertIn(f'@_serialize_json_file("models.json")\ndef {name}(', self.source)

    def test_unverified_exe_installers_are_not_launched(self):
        updater = self.function_text("run_engine_update")
        self.assertIn("尚未验证安装器签名/哈希", updater)
        self.assertNotIn("subprocess.run", updater)

    def test_settings_responses_use_redacted_serializer(self):
        serializer = self.function_text("public_settings")
        self.assertIn('"hf_token"', serializer)
        self.assertIn('"github_token"', serializer)
        self.assertIn('"gh_token"', serializer)
        self.assertIn('row["key"] = ""', serializer)
        self.assertIn("public_settings()", self.method_text("do_GET"))
        self.assertIn("public_settings()", self.method_text("do_POST"))

    def test_download_status_does_not_expose_request_credentials(self):
        redactor = self.function_text("public_dl_job")
        for key in ('"token"', '"authorization"', '"headers"', '"url"'):
            self.assertIn(key, redactor)
        self.assertIn("public_dl_job(j)", self.method_text("do_GET"))


if __name__ == "__main__":
    unittest.main()
