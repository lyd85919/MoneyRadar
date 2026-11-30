"""DNS over HTTPS（DoH）解析。

背景：部分国内网络环境对 ``v2ex.com`` 的 UDP/普通 DNS 解析会被污染，
返回无关地址（例如 Meta 的 IPv6），导致 HTTPS 连接失败或落到错误服务器。

本模块的做法是 **只修 DNS 可达性**：

1. 通过 HTTPS(有证书校验) 向公共 DoH 服务查询真实 A 记录；
2. 在发起连接时把该域名的解析结果固定为真实 IP，
   同时保留原始 Host 头与 SNI（TLS 校验仍然针对真实域名）。

不涉及任何登录绕过、验证码识别或反爬对抗。
"""

from __future__ import annotations

import socket
from contextlib import contextmanager
from typing import Iterator, Sequence

import requests

DEFAULT_RESOLVERS: tuple[str, ...] = (
    "https://dns.alidns.com/resolve",
    "https://cloudflare-dns.com/dns-query",
)


class DnsResolverError(RuntimeError):
    """DoH 解析失败。"""


def doh_resolve(
    host: str,
    resolvers: Sequence[str] = DEFAULT_RESOLVERS,
    timeout: float = 10.0,
) -> list[str]:
    """用 DoH 解析主机名，返回 IPv4 地址列表（失败抛 :class:`DnsResolverError`）。"""
    errors: list[str] = []
    for resolver in resolvers:
        try:
            response = requests.get(
                resolver,
                params={"name": host, "type": "A"},
                headers={"accept": "application/dns-json"},
                timeout=timeout,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:  # noqa: BLE001 - 汇总所有解析器错误后统一抛出
            errors.append(f"{resolver}: {exc}")
            continue

        addresses = [
            answer["data"]
            for answer in payload.get("Answer", []) or []
            if answer.get("type") == 1 and answer.get("data")
        ]
        if addresses:
            return addresses
        errors.append(f"{resolver}: 无 A 记录")
    raise DnsResolverError(f"DoH 解析 {host} 失败 -> {'; '.join(errors)}")


@contextmanager
def pinned_dns(host: str, ips: Sequence[str]) -> Iterator[None]:
    """在上下文内把 ``host`` 的解析固定到 ``ips``。"""
    if not ips:
        yield
        return

    original_getaddrinfo = socket.getaddrinfo

    def _getaddrinfo(hostname, port, family=0, type=0, proto=0, flags=0):  # type: ignore[no-untyped-def]
        if hostname == host:
            try:
                port_number = int(port)
            except (TypeError, ValueError):
                port_number = 0
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port_number))
                for ip in ips
            ]
        return original_getaddrinfo(hostname, port, family, type, proto, flags)

    socket.getaddrinfo = _getaddrinfo  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.getaddrinfo = original_getaddrinfo  # type: ignore[assignment]
