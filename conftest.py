"""Tests must never reach YouTube, Gemini or production Firestore: block every non-loopback connection."""

import ipaddress
import socket

import pytest

_real_connect = socket.socket.connect


def _guarded_connect(sock, address):
    host = address[0] if isinstance(address, tuple) else address
    try:
        loopback = isinstance(host, str) and (host == "localhost" or ipaddress.ip_address(host).is_loopback)
    except ValueError:
        loopback = False
    if sock.family == socket.AF_UNIX or loopback:
        return _real_connect(sock, address)
    raise RuntimeError(f"Test tried to open a network connection to {address!r}; mock the transport instead.")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
