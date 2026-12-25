"""Run the integration without Home Assistant and without a network."""

from __future__ import annotations

import socket

import pytest

from . import ha_stubs

ha_stubs.install()  # before any test module imports the integration


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if a test tries to reach the real cloud (and with it a real mower)."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("Tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
