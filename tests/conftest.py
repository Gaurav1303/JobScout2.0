"""Shared pytest fixtures. Tests never touch the real network."""

from __future__ import annotations

import email
import importlib.util
import os
import socket
from email import policy
from pathlib import Path

import httpx
import pytest
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult

# Checkpoints may only rebuild allow-listed types; a type missing from
# graph.build.CHECKPOINT_TYPES then fails tests instead of passing with a warning.
# (LangGraph reads this when first imported, which happens after conftest loads.)
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def mock_client_factory():
    """Returns a factory: given a handler(request) -> Response, builds an httpx.Client."""

    def _make(handler) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler))

    return _make


def _load_fixture_board():
    spec = importlib.util.spec_from_file_location("fixture_board", ROOT / "demo" / "fixture_board.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fixture_board(monkeypatch, tmp_path):
    """The offline board server on a free port, and a registry overrides file pointing at it.

    Yields ``(base_url, overrides_path)``. Companies: "Demo Greenhouse Co",
    "Demo Lever Co", "Demo Ashby Co", "Demo Amazon", "Demo Microsoft".
    """
    for var in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(var, "127.0.0.1,localhost")
    server = _load_fixture_board().start_in_thread()
    base = f"http://127.0.0.1:{server.server_port}"
    overrides = tmp_path / "companies.yaml"
    overrides.write_text((ROOT / "demo" / "companies.yaml").read_text().replace("http://127.0.0.1:8765", base))
    try:
        yield base, overrides
    finally:
        server.shutdown()
        server.server_close()


class Inbox:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):  # noqa: N802 - aiosmtpd's hook name
        self.messages.append((envelope.mail_from, list(envelope.rcpt_tos),
                              email.message_from_bytes(envelope.content, policy=policy.default)))
        return "250 OK"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def smtp_server():
    inbox = Inbox()

    def authenticate(server, session, envelope, mechanism, auth_data):
        ok = auth_data.login == b"me@example.com" and auth_data.password == b"app-password"
        return AuthResult(success=ok, handled=False)  # handled=False: the server sends the 235/535

    controller = Controller(inbox, hostname="127.0.0.1", port=free_port(), authenticator=authenticate,
                            auth_require_tls=False)
    controller.start()
    try:
        yield controller, inbox
    finally:
        controller.stop()
