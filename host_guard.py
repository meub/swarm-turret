"""Refuse requests addressed to a host name the turret doesn't answer to.

This stops DNS rebinding: a page on the internet points its own domain at the
turret's LAN address, and the browser then treats the turret as that page's own
origin. Socket.IO's same-origin check passes (it compares Origin with the
request's own Host header), so the page could arm and fire, and it could read
the camera. A rebound request still carries the attacker's domain in Host,
which is what this checks.
"""
import ipaddress
import re
from typing import Callable, Iterable

from config import ALLOWED_HOSTS

_NAME = re.compile(r'[a-z0-9-]+(\.[a-z0-9-]+)*')

REFUSAL = (b"Forbidden: unrecognized host name.\n"
           b"Open the turret by IP address or .local name, or add this name to "
           b"ALLOWED_HOSTS in config.py.\n")


def _hostname(host: str) -> str:
    """Host header without its port: '192.168.1.5:5000', 'pi.local', '[::1]:5000'."""
    host = host.strip().lower()
    if host.startswith('['):
        return host[1:].partition(']')[0]
    name, _, port = host.rpartition(':')
    return (name if name and port.isdigit() else host).rstrip('.')


def host_allowed(host: str, extra: Iterable[str] = ALLOWED_HOSTS) -> bool:
    """True if a Host header names this machine in a way public DNS can't fake:
    an IP address, a single-label name (localhost, raspberrypi), a .local (mDNS)
    name, or a name listed in ALLOWED_HOSTS."""
    name = _hostname(host)
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    if name in {e.lower() for e in extra}:
        return True
    if not _NAME.fullmatch(name):
        return False
    return '.' not in name or name.endswith('.local')


class HostGuard:
    """WSGI wrapper: 403 for any request whose Host header isn't allowed."""

    def __init__(self, wsgi_app: Callable) -> None:
        self._app = wsgi_app

    def __call__(self, environ: dict, start_response: Callable) -> Iterable[bytes]:
        if host_allowed(environ.get('HTTP_HOST', '')):
            return self._app(environ, start_response)
        start_response('403 Forbidden', [
            ('Content-Type', 'text/plain; charset=utf-8'),
            ('Content-Length', str(len(REFUSAL))),
        ])
        return [REFUSAL]
