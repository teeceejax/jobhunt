"""An HTTP transport for user-supplied addresses that only reaches public hosts.

Checking a hostname and then letting the HTTP client resolve it again is not
enough: a hostile DNS server can answer differently the second time ("DNS
rebinding"). This transport resolves once, checks every answer, and connects to a
checked address, while TLS still verifies the certificate for the hostname.
"""

from __future__ import annotations

import ipaddress
import socket

import httpx


class BlockedAddress(Exception):
    """The address is not a public website."""


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    # An IPv4 address written as IPv6 must be judged as the IPv4 address it is.
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


def public_addresses(host: str, port: int) -> list[str]:
    """Resolve a host. Refuses it if any of its addresses isn't public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise BlockedAddress(f"could not find the website '{host}'") from None
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses or not all(map(_is_public, addresses)):
        raise BlockedAddress(f"'{host}' is not a public website")
    return addresses


class PublicOnlyTransport(httpx.HTTPTransport):
    """Connects only to addresses that passed the check. Applies to redirects too."""

    def __init__(self) -> None:
        # No connection reuse: pooled connections are keyed by address, so one opened
        # for a hostname must not serve another that shares the same address.
        # Passing a transport also means environment proxies are not used.
        super().__init__(limits=httpx.Limits(max_keepalive_connections=0))

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.scheme not in ("http", "https"):
            raise BlockedAddress("only http and https addresses are supported")
        host = request.url.raw_host.decode("ascii")
        port = request.url.port or (443 if request.url.scheme == "https" else 80)
        addresses = public_addresses(host, port)
        *alternatives, last = addresses
        for address in alternatives:
            try:
                return self._send(request, host, address)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue  # e.g. IPv6 unreachable: try the next checked address
        return self._send(request, host, last)

    def _send(self, request: httpx.Request, host: str, address: str) -> httpx.Response:
        pinned = httpx.Request(
            request.method,
            request.url.copy_with(host=address),
            headers=request.headers,  # keeps the original Host header
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        return super().handle_request(pinned)
