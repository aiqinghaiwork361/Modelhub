"""SSRF-resistant HTTP transport for public model downloads.

Direct HTTPS requests pin the TCP connection to DNS addresses validated as
globally routable. Redirects are validated independently. An explicitly
configured proxy is treated as a trusted egress and cannot be DNS-pinned here.
"""
from __future__ import annotations

import functools
import http.client
import ipaddress
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


def validate_proxy_url(proxy: str) -> str | None:
    proxy = str(proxy or "").strip()
    if not proxy:
        return None
    parsed = urllib.parse.urlsplit(proxy)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("代理地址格式无效；仅支持 http(s)://host:port")
    try:
        port = parsed.port
        if port is not None and not (1 <= port <= 65535):
            raise ValueError()
    except ValueError:
        raise ValueError("代理端口无效") from None
    return proxy


def resolve_public_addresses(host: str, port: int) -> list[str]:
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        try:
            addresses = []
            for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
                address = ipaddress.ip_address(item[4][0].split("%")[0])
                if address not in addresses:
                    addresses.append(address)
        except Exception as exc:
            raise ValueError(f"无法解析 URL 主机：{host}") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("URL 主机解析到非公网地址，已拒绝")
    return [str(address) for address in addresses]


def validate_public_https_url(url: str):
    """Reject non-HTTPS, credentials, local names, and private/reserved DNS targets."""
    parsed = urllib.parse.urlsplit(str(url or ""))
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("下载 URL 必须是无凭据的 HTTPS 地址")
    if parsed.fragment:
        raise ValueError("下载 URL 不允许包含 fragment")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((
        ".localhost", ".local", ".localdomain", ".lan", ".home.arpa",
        ".internal", ".intranet", ".corp", ".test", ".invalid",
    )):
        raise ValueError("下载 URL 指向本机或内部域名，已拒绝")
    try:
        port = parsed.port
        if port is not None and not (1 <= port <= 65535):
            raise ValueError()
    except ValueError:
        raise ValueError("下载 URL 端口无效") from None
    resolve_public_addresses(host, port or 443)
    return parsed


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, *args, pinned_ips=None, **kwargs):
        self._pinned_ips = list(pinned_ips or [])
        super().__init__(host, *args, **kwargs)

    def connect(self):
        last_error = None
        for ip in self._pinned_ips:
            sock = None
            try:
                sock = socket.create_connection((ip, self.port), self.timeout, self.source_address)
                if self._tunnel_host:
                    self._tunnel()
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                return
            except OSError as exc:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                last_error = exc
        if last_error:
            raise last_error
        raise OSError("没有可用的已验证公网地址")


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        parsed = validate_public_https_url(request.full_url)
        addresses = resolve_public_addresses(parsed.hostname, parsed.port or 443)
        connection = functools.partial(_PinnedHTTPSConnection, pinned_ips=addresses)
        return self.do_open(
            connection, request, context=self._context, check_hostname=self._check_hostname
        )


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        old = urllib.parse.urlsplit(request.full_url)
        new = validate_public_https_url(new_url)
        if old.scheme.lower() == "https" and new.scheme.lower() != "https":
            raise urllib.error.HTTPError(new_url, code, "拒绝 HTTPS 降级重定向", headers, fp)
        return super().redirect_request(request, fp, code, message, headers, new_url)


def _safe_opener(proxy: str = ""):
    proxy = validate_proxy_url(proxy)
    if proxy:
        # Explicit proxy is a trusted egress; local code cannot pin its upstream DNS/socket.
        handlers = [
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}),
            _SafeRedirectHandler(),
        ]
    else:
        handlers = [_PinnedHTTPSHandler(), _SafeRedirectHandler()]
    return urllib.request.build_opener(*handlers)


def open_download(request, *, proxy: str = "", timeout: float = 30,
                  urlopen=urllib.request.urlopen, build_opener=urllib.request.build_opener):
    """Open a public HTTPS download, validating its URL and every redirect hop."""
    url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
    validate_public_https_url(url)
    proxy = validate_proxy_url(proxy)
    if proxy:
        opener = build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}),
            _SafeRedirectHandler(),
        )
        return opener.open(request, timeout=timeout)
    opener = build_opener(_PinnedHTTPSHandler(), _SafeRedirectHandler())
    return opener.open(request, timeout=timeout)


def test_proxy(proxy: str, *, mirror: str = "hf-mirror", timeout: float = 12,
               urlopen=urllib.request.urlopen, build_opener=urllib.request.build_opener,
               clock=time.time) -> dict[str, Any]:
    proxy = str(proxy or "").strip()
    base = "https://huggingface.co" if mirror == "official" else "https://hf-mirror.com"
    started = clock()
    try:
        request = urllib.request.Request(
            base + "/api/models?limit=1", headers={"User-Agent": "ModelHub/3.0"}
        )
        response = open_download(
            request, proxy=proxy, timeout=timeout, urlopen=urlopen, build_opener=build_opener
        )
        try:
            response.read(64)
        finally:
            response.close()
        return {"ok": True, "ms": round((clock() - started) * 1000), "base": base,
                "proxy": proxy or "直连"}
    except Exception as exc:
        return {"ok": False, "error": f"测试失败：{exc}",
                "hint": "检查代理地址是否在线，或更换镜像源。", "base": base}
