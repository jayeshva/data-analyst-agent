"""Optional password protection (ANALYST_PASSWORD)."""

import pytest
from fastapi.testclient import TestClient

from analyst import auth, server


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ANALYST_PASSWORD", "s3cret-pass")
    monkeypatch.setattr(auth, "THROTTLE", auth.Throttle())
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    return TestClient(server.app)


def test_open_when_no_password(monkeypatch):
    monkeypatch.delenv("ANALYST_PASSWORD", raising=False)
    c = TestClient(server.app)
    assert c.get("/api/auth").json() == {"required": False, "ok": True}
    assert c.get("/api/demos").status_code == 200


def test_api_needs_sign_in(client):
    assert client.get("/api/health").status_code == 200  # health stays open for the host
    assert client.get("/api/auth").json() == {"required": True, "ok": False}
    assert client.get("/api/demos").status_code == 401
    assert client.post("/api/login", json={"password": "wrong"}).status_code == 401
    r = client.post("/api/login", json={"password": "s3cret-pass"})
    assert r.status_code == 200 and auth.COOKIE in r.cookies
    assert client.get("/api/demos").status_code == 200
    client.post("/api/logout")
    client.cookies.clear()
    assert client.get("/api/demos").status_code == 401


def test_tokens_are_signed_and_tied_to_the_password(monkeypatch):
    monkeypatch.setenv("ANALYST_PASSWORD", "one")
    token = auth.make_token()
    assert auth.valid(token)
    assert not auth.valid(token[:-1] + ("0" if token[-1] != "0" else "1"))  # tampered
    monkeypatch.setenv("ANALYST_PASSWORD", "two")
    assert not auth.valid(token)  # password changed -> signed out


def test_repeated_wrong_passwords_lock_out(client):
    for _ in range(auth.MAX_FAILURES):
        assert client.post("/api/login", json={"password": "nope"}).status_code == 401
    assert client.post("/api/login", json={"password": "s3cret-pass"}).status_code == 429
