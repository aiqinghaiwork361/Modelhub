import urllib.error
import urllib.request
import unittest
from pathlib import Path
from unittest.mock import patch

from modelhub_core.services import download_policy, download_transport


class PublicDownloadPolicyTests(unittest.TestCase):
    def test_accepts_only_hugging_face_repo_download_shape(self):
        job = download_policy.build_public_download_job({
            "kind": "download", "repo": "owner/model", "file": "Q4/model.gguf", "quant": "Q4"
        })
        self.assertEqual(job, {
            "kind": "download", "origin": "public_api", "repo": "owner/model",
            "file": "Q4/model.gguf", "quant": "Q4", "register": True,
        })

    def test_rejects_internal_job_kinds(self):
        for kind in ("engine", "comfyui", "convert"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                download_policy.build_public_download_job({"kind": kind, "repo": "owner/model"})

    def test_preserves_only_validated_legacy_model_metadata(self):
        job = download_policy.build_public_download_job({
            "kind": "download", "repo": "owner/model", "name": "Model Q4",
            "size_gb": 12.5, "register": True,
            "meta": {"id": "owner-model", "name": "Model", "repo": "owner/model", "uncensored": False},
        })
        self.assertEqual(job["meta"]["repo"], "owner/model")
        self.assertEqual(job["size_gb"], 12.5)
        self.assertTrue(job["register"])
        with self.assertRaises(ValueError):
            download_policy.build_public_download_job({
                "repo": "owner/model", "register": "yes",
            })
        with self.assertRaises(ValueError):
            download_policy.build_public_download_job({
                "repo": "owner/model", "meta": {"repo": "other/repo"},
            })

    def test_rejects_caller_supplied_url_or_destination(self):
        for key, value in (("url", "https://example.com/file"), ("dest", "C:/Windows/file")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                download_policy.build_public_download_job({"repo": "owner/model", key: value})

    def test_rejects_invalid_repository_and_traversal_file(self):
        for payload in (
            {"repo": "https://huggingface.co/owner/model"},
            {"repo": "../model"},
            {"repo": "owner/model", "file": "../outside.gguf"},
            {"repo": "owner/model", "file": r"folder\..\outside.gguf"},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                download_policy.build_public_download_job(payload)

    def test_retry_policy_excludes_internal_jobs(self):
        self.assertTrue(download_policy.is_retryable_public_download_job({
            "kind": "download", "repo": "owner/model", "url": "https://huggingface.co/file",
            "dest": "/models/file.gguf",
        }))
        for job in (
            {"kind": "engine", "repo": "owner/model"},
            {"kind": "convert", "repo": "owner/model"},
            {"kind": "download", "url": "https://example.com/file"},
        ):
            self.assertFalse(download_policy.is_retryable_public_download_job(job))
        self.assertTrue(download_policy.is_retryable_public_download_job({
            "kind": "download", "repo": "owner/comfy-model", "register": False,
            "dest": "C:/ComfyUI/models/checkpoints/model.safetensors",
        }))


class DownloadTransportSecurityTests(unittest.TestCase):
    def test_requires_https_and_rejects_local_or_private_addresses(self):
        for url in (
            "http://8.8.8.8/file",
            "https://127.0.0.1/file",
            "https://10.0.0.2/file",
            "https://localhost/file",
            "https://user:pass@8.8.8.8/file",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                download_transport.validate_public_https_url(url)

    @patch("modelhub_core.services.download_transport.socket.getaddrinfo")
    def test_rejects_dns_answers_mixing_public_and_private_addresses(self, getaddrinfo):
        getaddrinfo.return_value = [
            (2, 1, 6, "", ("93.184.216.34", 443)),
            (2, 1, 6, "", ("10.0.0.8", 443)),
        ]
        with self.assertRaises(ValueError):
            download_transport.validate_public_https_url("https://model.example/file")

    @patch("modelhub_core.services.download_transport.socket.getaddrinfo")
    def test_accepts_only_all_public_dns_answers(self, getaddrinfo):
        getaddrinfo.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
        parsed = download_transport.validate_public_https_url("https://model.example/file")
        self.assertEqual(parsed.hostname, "model.example")

    def test_redirect_target_is_revalidated(self):
        handler = download_transport._SafeRedirectHandler()
        request = urllib.request.Request("https://example.com/file")
        with self.assertRaises(ValueError):
            handler.redirect_request(request, None, 302, "Found", {}, "https://127.0.0.1/private")

    def test_explicit_local_proxy_is_allowed_but_validated(self):
        self.assertEqual(
            download_transport.validate_proxy_url("http://127.0.0.1:7890"),
            "http://127.0.0.1:7890",
        )
        with self.assertRaises(ValueError):
            download_transport.validate_proxy_url("file:///tmp/proxy")


    def test_fastapi_and_legacy_download_routes_share_the_narrow_policy(self):
        root = Path(__file__).resolve().parents[1]
        api_source = (root / "modelhub_core" / "api.py").read_text(encoding="utf-8")
        legacy_source = (root / "app.py").read_text(encoding="utf-8")
        self.assertIn("build_public_download_job(b.model_dump())", api_source)
        self.assertIn("is_retryable_public_download_job(job)", api_source)
        self.assertIn("build_public_download_job(body)", legacy_source)
        self.assertIn("is_retryable_public_download_job(job)", legacy_source)
        self.assertNotIn('legacy.dl_add({"kind":b.kind', api_source)

    def test_hugging_face_and_webhook_requests_use_safe_transport(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "app.py").read_text(encoding="utf-8")
        self.assertIn("with urlopen_dl(req, timeout=12)", source)
        self.assertIn("with urlopen_dl(req, timeout=15)", source)
        self.assertIn('headers["Authorization"] = f"Bearer {token}"', source)
        self.assertNotIn('url += f"?token=', source)
        self.assertIn("download_transport.open_download(req, timeout=10)", source)

    def test_health_probes_reject_public_hosts_and_redirects(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "app.py").read_text(encoding="utf-8")
        self.assertIn("def _health_url_allowed(url):", source)
        self.assertIn("ip.is_private or ip.is_loopback", source)
        self.assertIn("class _NoHealthRedirect", source)
        self.assertIn("opener = urllib.request.build_opener(_NoHealthRedirect)", source)

    def test_download_status_allowlist_redacts_credentials_and_paths(self):
        public = download_policy.public_download_job({
            "id": "job-1", "name": "Model", "status": "error", "done": 10, "total": 20,
            "token": "hf-secret", "url": "https://mirror.example/file?token=hf-secret",
            "dest": "C:/Users/private/models/model.gguf", "headers": {"Authorization": "Bearer hf-secret"},
            "proxy": "http://user:password@127.0.0.1:7890",
            "error": "request failed token=hf-secret",
        })
        self.assertEqual(public["id"], "job-1")
        self.assertNotIn("token", public)
        self.assertNotIn("url", public)
        self.assertNotIn("dest", public)
        self.assertNotIn("headers", public)
        self.assertNotIn("proxy", public)
        self.assertNotIn("hf-secret", public["error"])


if __name__ == "__main__":
    unittest.main()
