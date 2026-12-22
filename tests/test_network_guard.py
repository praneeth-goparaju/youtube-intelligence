import socket

import pytest


def test_outbound_connections_are_blocked_in_tests():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock, pytest.raises(RuntimeError, match="network"):
        sock.connect(("142.250.0.1", 443))
