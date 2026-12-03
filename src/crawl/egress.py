"""Destination policy for outbound fetches (SSRF defense).

Call check_destination before every hop, including each redirect, and connect
only to the addresses it returns so a second DNS answer cannot swap the target.
"""

import ipaddress
import re
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

ALLOWED_PORTS = {"http": 80, "https": 443}
NAT64 = ipaddress.ip_network("64:ff9b::/96")
LEGACY_IPV4 = re.compile(r"[0-9a-fA-FxX.]+")


class Refused(Exception):
    """The destination is not allowed. The message is safe to record."""


def system_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if ip.version == 6:
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is None and ip in NAT64:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None:
            ip = embedded
    return ip.is_global and not ip.is_multicast


def _literal(host: str) -> str | None:
    """Return the address if host is an IP literal in any form the OS accepts."""
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if LEGACY_IPV4.fullmatch(host):
        try:  # decimal, hex and short forms such as 2130706433 or 0x7f.1
            return socket.inet_ntoa(socket.inet_aton(host))
        except OSError:
            return None
    return None


def check_destination(url: str, resolve: Callable[[str], list[str]] = system_resolver) -> list[str]:
    """Return the public addresses for url's host, or raise Refused."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_PORTS:
        raise Refused(f"scheme {scheme or '(none)'} is not allowed")
    if parts.username is not None or parts.password is not None:
        raise Refused("credentials in URL are not allowed")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise Refused("URL has no host")
    try:
        port = parts.port
    except ValueError:
        raise Refused("invalid port") from None
    if port not in (None, ALLOWED_PORTS[scheme]):
        raise Refused(f"port {port} is not allowed")
    literal = _literal(host)
    if literal is not None:
        addresses = [literal]
    else:
        try:
            addresses = list(resolve(host))
        except (OSError, KeyError):
            addresses = []
        if not addresses:
            raise Refused(f"{host} does not resolve")
    for address in addresses:
        if not _public(address):
            raise Refused(f"{host} is not a public address")
    return addresses
