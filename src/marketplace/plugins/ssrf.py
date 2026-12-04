"""SSRF protection and egress validation for upstream plugin connectors."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from marketplace.domain.exceptions import SecurityBlockedError

FORBIDDEN_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata",
}


def is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or str(ip) == "169.254.169.254"
    )


def validate_plugin_endpoint(
    endpoint_url: str,
    allowed_hosts: list[str],
    *,
    resolve_dns: bool = True,
    allow_private_egress: bool = False,
) -> str:
    """Validate HTTPS scheme, host allowlist, and non-private DNS/IP resolution."""
    parsed = urlparse(endpoint_url.strip())
    if parsed.scheme.lower() != "https":
        raise SecurityBlockedError("Plugin connector endpoints must use HTTPS")
    if not parsed.hostname:
        raise SecurityBlockedError("Plugin endpoint URL must include a hostname")

    host = parsed.hostname.lower()
    if host not in {h.lower() for h in allowed_hosts}:
        raise SecurityBlockedError(f"Host '{host}' is not in the connector's approved allowedHosts list")

    if not allow_private_egress:
        if host in FORBIDDEN_HOSTNAMES or host.endswith(".local") or host.endswith(".internal"):
            raise SecurityBlockedError(f"Host '{host}' is blocked by SSRF policy")
        try:
            ipaddress.ip_address(host)
            if is_forbidden_ip(host):
                raise SecurityBlockedError(f"IP literal '{host}' is blocked by SSRF policy")
        except ValueError:
            pass

        if resolve_dns:
            try:
                infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
            except socket.gaierror:
                infos = []
            for info in infos:
                addr = str(info[4][0])
                if is_forbidden_ip(addr):
                    raise SecurityBlockedError(
                        f"Resolved IP '{addr}' for '{host}' is a private/loopback/metadata address"
                    )

    return endpoint_url.strip()
