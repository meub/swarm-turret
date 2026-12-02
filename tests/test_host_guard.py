import pytest

from host_guard import HostGuard, host_allowed


@pytest.mark.parametrize('host', [
    '192.168.1.172:5000',
    '192.168.1.172',
    '127.0.0.1:5055',
    'localhost:5055',
    'raspberrypi',
    'raspberrypi.local:5000',
    'RaspberryPi.LOCAL',
    'raspberrypi.local.:5000',   # fully qualified form
    '[::1]:5000',
    '[fe80::1]',
])
def test_own_addresses_are_allowed(host: str) -> None:
    assert host_allowed(host, extra=[])


@pytest.mark.parametrize('host', [
    'evil.example:5000',         # a rebound public domain
    'evil.example',
    'evil.example.',
    '192.168.1.172.evil.example:5000',
    'raspberrypi.local.evil.example',
    'localhost.evil.example',
    'turret.lan:5000',           # might be ours, but only if it's listed
    '',
    ':5000',
    'evil example',
])
def test_other_names_are_refused(host: str) -> None:
    assert not host_allowed(host, extra=[])


def test_listed_names_are_allowed() -> None:
    assert host_allowed('turret.lan:5000', extra=['Turret.lan'])
    assert not host_allowed('other.lan:5000', extra=['turret.lan'])


class Inner:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, environ: dict, start_response) -> list[bytes]:
        self.calls += 1
        start_response('200 OK', [])
        return [b'ok']


def call(app: HostGuard, environ: dict) -> tuple[str, bytes]:
    seen: list[str] = []
    body = b''.join(app(environ, lambda status, headers: seen.append(status)))
    return seen[0], body


def test_guard_passes_own_host_through() -> None:
    inner = Inner()
    assert call(HostGuard(inner), {'HTTP_HOST': '192.168.1.172:5000'}) == ('200 OK', b'ok')
    assert inner.calls == 1


def test_guard_refuses_a_rebound_host_before_the_app_sees_it() -> None:
    inner = Inner()
    status, body = call(HostGuard(inner), {'HTTP_HOST': 'evil.example:5000'})
    assert status.startswith('403') and b'ALLOWED_HOSTS' in body
    assert call(HostGuard(inner), {})[0].startswith('403')  # no Host header at all
    assert inner.calls == 0
