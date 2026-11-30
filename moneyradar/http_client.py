"""统一的 HTTP 客户端。

职责：重试、限速（低频采集）、编码嗅探、DNS 修正、挑战页识别。
所有适配器共用同一个客户端，便于统一控制采集频率。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from moneyradar.dns import DnsResolverError, doh_resolve, pinned_dns

# 出现这些特征说明拿到的是验证码 / 人机校验页，而不是数据页
_CHALLENGE_MARKERS = (
    "AliyunCaptcha",
    "aliyunCaptcha",
    "验证码",
    "安全验证",
    "人机验证",
    "Just a moment",
    "/verification?",
    "captcha",
    "滑动验证",
)

_CHARSET_RE = re.compile(rb"""charset\s*=\s*["']?([\w-]+)""", re.I)

# 部分站点（如猿急送）在首次访问时会返回一个极小的 403 页面，并在响应头里
# 下发一个会话 cookie，页面内再用 `window.location.href` 重新请求同一地址。
# 这属于「站点下发 cookie -> 浏览器自动重试」的常规行为，**不是验证码、不是
# 登录墙**，因此客户端按浏览器的等价做法处理：接受 cookie 后重试同一 URL。
_REDIRECT_SCRIPT_RE = re.compile(
    r"""window\.location(?:\.href)?\s*=\s*["']([^"']+)["']""", re.I
)


class SourceBlockedError(RuntimeError):
    """来源站点返回了验证码 / 人机校验页面。"""


class HttpError(RuntimeError):
    """HTTP 请求失败。"""


def decode_content(content: bytes, headers: Mapping[str, str]) -> str:
    """按声明编码解码；没有声明时按 UTF-8 兜底（中文站点基本都是 UTF-8）。"""
    declared = headers.get("Content-Type", "") or headers.get("content-type", "")
    match = re.search(r"charset\s*=\s*([\w-]+)", declared, re.I)
    encodings = []
    if match:
        encodings.append(match.group(1))
    sniff = _CHARSET_RE.search(content[:400])
    if sniff:
        encodings.append(sniff.group(1).decode("ascii", "ignore"))
    encodings.append("utf-8")
    for encoding in encodings:
        try:
            return content.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return content.decode("utf-8", errors="replace")


def looks_like_challenge(text: str) -> bool:
    """判断响应是否为验证码 / 人机校验页面。"""
    head = text[:4000]
    return any(marker in head for marker in _CHALLENGE_MARKERS)


@dataclass
class FetchResult:
    """一次请求的原始结果。"""

    url: str
    status: int
    text: str
    elapsed: float
    from_cache: bool = False


class HttpClient:
    """带重试、限速、DoH 修正的 requests 封装。"""

    def __init__(
        self,
        user_agent: str = "MoneyRadar/0.1",
        timeout: float = 25.0,
        max_retries: int = 3,
        backoff: float = 1.5,
        rate_limit: float = 2.0,
        doh_enabled: bool = False,
        doh_resolvers: tuple[str, ...] | None = None,
        doh_hosts: tuple[str, ...] | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.timeout = timeout
        self.backoff = backoff
        self.rate_limit = rate_limit
        self.doh_enabled = doh_enabled
        self.doh_resolvers = doh_resolvers or ()
        self.doh_hosts = set(doh_hosts or ())

        self._session = requests.Session()
        self._session.headers.update({"User-Agent": user_agent})
        retry = Retry(
            total=max_retries,
            connect=max_retries,
            read=max_retries,
            backoff_factor=backoff,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD"}),
            raise_on_status=False,
            respect_retry_after_header=True,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=8)
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)

        self._last_request: dict[str, float] = {}
        self._dns_cache: dict[str, list[str]] = {}
        self.request_count = 0

    # ------------------------------------------------------------------
    def _throttle(self, host: str) -> None:
        if self.rate_limit <= 0:
            return
        last = self._last_request.get(host)
        now = time.monotonic()
        if last is not None:
            wait = self.rate_limit - (now - last)
            if wait > 0:
                time.sleep(wait)
        self._last_request[host] = time.monotonic()

    def _resolve_over_doh(self, host: str) -> list[str] | None:
        if not (self.doh_enabled and host in self.doh_hosts):
            return None
        if host in self._dns_cache:
            return self._dns_cache[host]
        try:
            addresses = doh_resolve(host, self.doh_resolvers)
        except DnsResolverError:
            return None
        self._dns_cache[host] = addresses
        return addresses

    # ------------------------------------------------------------------
    def get(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> requests.Response:
        host = urlparse(url).hostname or ""
        self._throttle(host)
        pinned = self._resolve_over_doh(host)
        try:
            if pinned:
                with pinned_dns(host, pinned):
                    response = self._session.get(
                        url, params=params, headers=headers, timeout=timeout or self.timeout
                    )
            else:
                response = self._session.get(
                    url, params=params, headers=headers, timeout=timeout or self.timeout
                )
        except requests.RequestException as exc:
            raise HttpError(f"请求失败 {url}: {exc}") from exc
        self.request_count += 1
        return response

    # ------------------------------------------------------------------
    def get_text(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        raise_for_status: bool = True,
    ) -> FetchResult:
        started = time.monotonic()
        response = self.get(url, params=params, headers=headers, timeout=timeout)
        if raise_for_status and response.status_code >= 400:
            raise HttpError(f"HTTP {response.status_code} {url}")
        text = decode_content(response.content, response.headers)
        return FetchResult(
            url=response.url,
            status=response.status_code,
            text=text,
            elapsed=time.monotonic() - started,
        )

    def get_text_with_handshake(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        handshake_retries: int = 2,
    ) -> FetchResult:
        """取文本；遇到「下发 cookie + JS 跳转」的软拦截时按浏览器行为重试。

        重试只会重复请求**同一个公开 URL**（会话 cookie 由站点自己下发），
        不涉及验证码识别、不构造任何凭证、不伪造身份。
        """
        result = self.get_text(
            url,
            params=params,
            headers=headers,
            timeout=timeout,
            raise_for_status=False,
        )
        attempt = 0
        while result.status in (403, 412) and attempt < handshake_retries:
            match = _REDIRECT_SCRIPT_RE.search(result.text[:2000])
            if not match:
                break
            target = urljoin(result.url, match.group(1).strip())
            time.sleep(self.backoff)
            result = self.get_text(target, timeout=timeout, raise_for_status=False)
            attempt += 1
        if result.status >= 400:
            raise HttpError(f"HTTP {result.status} {result.url}")
        return result

    def get_json(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        result = self.get_text(url, params=params, headers=headers, timeout=timeout)
        import json

        try:
            return json.loads(result.text)
        except ValueError as exc:
            raise HttpError(f"返回内容不是合法 JSON: {url} ({exc})") from exc

    def get_xml(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        """取 XML/RSS 文本；若命中验证码页则抛 :class:`SourceBlockedError`。"""
        result = self.get_text(url, params=params, headers=headers, timeout=timeout)
        if looks_like_challenge(result.text):
            raise SourceBlockedError(f"{url} 返回验证码/人机校验页面，停止采集该来源")
        return result.text

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
