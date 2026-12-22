import urllib.error
import urllib.request
import unittest
from unittest.mock import patch

from modelhub_core.services import download_policy, download_transport


class PublicDownloadPolicyTests(unittest.TestCase):
    def test_accepts_only_hugging_face_repo_download_shape(self):
        job = download_policy.build_public_download_job({
            "kind": "download", "repo": "owner/model", "file": "Q4/model.gguf", "quant": "Q4"
        })
        self.assertEqual(job, {
            "kind": "download", "origin": "public_api", "repo": "owner/model",
            "file": "Q4/model.gguf", "quant": "Q4",
        })

    def test_rejects_internal_job_kinds(self):
        for kind in ("engine", "comfyui", "convert"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                download_policy.build_public_download_job({"kind": kind, "repo": "owner/model"})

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


if __name__ == "__main__":
    unittest.main()
