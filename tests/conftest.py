"""Shared test setup: a fictional candidate and no network access."""
import os
import socket
from pathlib import Path

import pytest

# Must be set before any project module reads its paths.
os.environ["JOB_AGENT_DATA_DIR"] = str(Path(__file__).resolve().parents[1] / "examples")

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "", None}
real_connect = socket.socket.connect
real_getaddrinfo = socket.getaddrinfo


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Lets tests reach the local dashboard server only."""

    def connect(self, address):
        if isinstance(address, tuple) and address[0] not in LOCAL_HOSTS:
            raise OSError(f"Network access is blocked in tests: {address[0]}")
        return real_connect(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if host not in LOCAL_HOSTS:
            raise OSError(f"Network access is blocked in tests: {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
