import socket

import httpx
import pytest

from app.sources import _validate_public_url, fetch_website_text


def _result(ip):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]


def test_rejects_private_literal_ip():
    with pytest.raises(ValueError, match="public IP"):
        _validate_public_url("http://127.0.0.1")


def test_rejects_private_dns_resolution(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _result("10.0.0.5"))
    with pytest.raises(ValueError, match="public IP"):
        _validate_public_url("https://internal.example")


def test_rejects_mixed_public_and_private_dns_answers(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _result("8.8.8.8") + _result("192.168.1.10"))
    with pytest.raises(ValueError, match="public IP"):
        _validate_public_url("https://example.test")


def test_rejects_credentials_and_nonstandard_ports():
    with pytest.raises(ValueError, match="public HTTP or HTTPS"):
        _validate_public_url("https://user:pass@example.com")
    with pytest.raises(ValueError, match="standard HTTP or HTTPS port"):
        _validate_public_url("https://example.com:8443")


def test_redirect_to_private_host_is_rejected(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: _result("8.8.8.8"))
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(302, headers={"location": "http://127.0.0.1"}))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(transport=transport, **kwargs))
    with pytest.raises(ValueError, match="public IP"):
        fetch_website_text("https://example.com")


def test_rejects_oversized_response(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _result("8.8.8.8"))
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * 1_000_001))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(transport=transport, **kwargs))
    with pytest.raises(ValueError, match="too large"):
        fetch_website_text("https://example.com")


def test_extracts_text_from_public_response(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _result("8.8.8.8"))
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"<html><title>Demo</title><p>Public page</p></html>"))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(transport=transport, **kwargs))
    assert "Public page" in fetch_website_text("https://example.com")
