"""Guard for outbound requests to user-supplied targets (uptime checks, webhooks)."""

import ipaddress
import socket
from urllib.parse import urlsplit

from .config import get_settings


class UnsafeTarget(ValueError):
    pass


def _check_ip(ip: str) -> None:
    a = ipaddress.ip_address(ip)
    if a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified:
        raise UnsafeTarget(f"{ip} is a private or reserved address")


def check_host(host: str, port: int) -> None:
    """Resolve host and refuse private/reserved addresses unless CG_ALLOW_PRIVATE_TARGETS is set."""
    if get_settings().allow_private_targets:
        return
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeTarget(f"cannot resolve {host}") from exc
    for info in infos:
        _check_ip(info[4][0])


def check_url(url: str) -> None:
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise UnsafeTarget("only http(s) URLs are allowed")
    check_host(u.hostname, u.port or (443 if u.scheme == "https" else 80))
