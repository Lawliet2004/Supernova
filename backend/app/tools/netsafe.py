"""Outbound-request safety for tools that take a user-supplied host.

* ``normalize_domain`` turns user input into a canonical, public-looking DNS name or refuses.
* ``resolve_public`` resolves a host and refuses if *any* address is private, loopback,
  link-local, multicast, reserved or otherwise non-global (SSRF protection).

Residual risk (documented in docs/SECURITY.md): HTTP fetches resolve again inside httpx, so a
DNS-rebinding attacker controlling the target's DNS could swap the address between checks.
TCP port checks connect to the already-validated IP, so they are not affected.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urlsplit

from app.tools.base import ToolError

_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".intranet",
                     ".invalid", ".test", ".example", ".onion", ".arpa")


def normalize_domain(raw: str) -> str:
    """'HTTPS://WWW.Example.com/path' -> 'www.example.com'. Raises ToolError if unusable."""
    text = raw.strip().lower()
    if not text:
        raise ToolError("Enter a domain name like example.com.", code="invalid_arguments")
    if "://" in text:
        text = urlsplit(text).hostname or ""
    text = text.split("/")[0].split("?")[0].split("#")[0]
    if "@" in text:
        raise ToolError("Domains cannot contain '@'.", code="invalid_arguments")
    text = text.rsplit(":", 1)[0] if text.count(":") == 1 else text  # drop :port
    text = text.rstrip(".")
    try:
        ipaddress.ip_address(text.strip("[]"))
    except ValueError:
        pass
    else:
        raise ToolError("Use a domain name, not an IP address.", code="invalid_arguments")
    try:
        ascii_name = text.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ToolError("That is not a valid domain name.", code="invalid_arguments") from exc
    if ascii_name == "localhost" or ascii_name.endswith(_BLOCKED_SUFFIXES):
        raise ToolError("Internal or reserved domain names are not allowed.",
                        code="forbidden_target")
    labels = ascii_name.split(".")
    if len(labels) < 2 or len(ascii_name) > 253 or not all(_LABEL.match(lbl) for lbl in labels):
        raise ToolError("That is not a valid public domain name.", code="invalid_arguments")
    if labels[-1].isdigit():
        raise ToolError("That is not a valid public domain name.", code="invalid_arguments")
    return ascii_name


def is_public_ip(addr: str) -> bool:
    ip = ipaddress.ip_address(addr)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def resolve_public(host: str) -> list[str]:
    """All addresses for ``host``; refuses unless every one is a public, global address."""
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ToolError(f"Could not resolve {host}.", code="not_found") from exc
    addrs = sorted({str(info[4][0]) for info in infos})
    if not addrs:
        raise ToolError(f"Could not resolve {host}.", code="not_found")
    if not all(is_public_ip(a) for a in addrs):
        raise ToolError(f"{host} resolves to a private or reserved address; refusing.",
                        code="forbidden_target")
    return addrs
