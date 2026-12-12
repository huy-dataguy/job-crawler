"""Auth API production: username/password → JWT nội bộ, rồi Bearer JWT."""
import hashlib
import importlib
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from fastapi import HTTPException

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

api = importlib.import_module("api.index")

SECRET = "test-session-secret-0123456789abcdef"
USERNAME = "admin"
PASSWORD = "correct-horse-battery-staple"
SALT = b"0123456789abcdef"
ITERS = 1000


def _hash(pw: str = PASSWORD) -> str:
    d = hashlib.pbkdf2_hmac("sha256", pw.encode(), SALT, ITERS)
    return f"pbkdf2_sha256${ITERS}${SALT.hex()}${d.hex()}"


def _req(path: str = "/api/jobs"):
    return SimpleNamespace(url=SimpleNamespace(path=path))


def _token(username: str = USERNAME, *, secret: str = SECRET, ttl: int = 3600,
           issuer: str = api.SESSION_ISSUER) -> str:
    now = int(time.time())
    return jwt.encode(
        {"sub": username, "username": username, "iat": now, "exp": now + ttl,
         "iss": issuer},
        secret, algorithm="HS256")


@pytest.fixture(autouse=True)
def auth_env(monkeypatch):
    monkeypatch.setenv("AUTH_USERNAME", USERNAME)
    monkeypatch.setenv("AUTH_PASSWORD_HASH", _hash())
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    yield


def test_thieu_header_la_401():
    with pytest.raises(HTTPException) as e:
        api.require_user(_req(), authorization="")
    assert e.value.status_code == 401


def test_sai_scheme_la_401():
    with pytest.raises(HTTPException) as e:
        api.require_user(_req(), authorization="Basic abcdef")
    assert e.value.status_code == 401


def test_route_login_duoc_phep_khong_co_jwt():
    assert api.require_user(_req("/api/auth/login"), authorization="") == "public"


def test_jwt_dung_tra_ve_username():
    assert api.require_user(_req(), authorization=f"Bearer {_token()}") == USERNAME


def test_jwt_sai_secret_la_401():
    with pytest.raises(HTTPException) as e:
        api.require_user(_req(), authorization=f"Bearer {_token(secret='wrong')}")
    assert e.value.status_code == 401


def test_jwt_het_han_la_401():
    with pytest.raises(HTTPException) as e:
        api.require_user(_req(), authorization=f"Bearer {_token(ttl=-10)}")
    assert e.value.status_code == 401


def test_jwt_sai_issuer_la_401():
    with pytest.raises(HTTPException) as e:
        api.require_user(_req(), authorization=f"Bearer {_token(issuer='other')}")
    assert e.value.status_code == 401


def test_auth_disabled_chi_hieu_ngoai_vercel(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    assert api.require_user(_req(), authorization="") == "local"
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(HTTPException):
        api.require_user(_req(), authorization="")


def test_thieu_session_secret_thi_503(monkeypatch):
    monkeypatch.delenv("SESSION_SECRET")
    with pytest.raises(HTTPException) as e:
        api.require_user(_req(), authorization="Bearer anything")
    assert e.value.status_code == 503


def test_login_dung_cap_jwt(monkeypatch):
    monkeypatch.setattr(api.time, "sleep", lambda *_: None)
    out = api.auth_login(api.LoginIn(username=USERNAME, password=PASSWORD))
    assert out["username"] == USERNAME
    payload = jwt.decode(out["token"], SECRET, algorithms=["HS256"],
                         issuer=api.SESSION_ISSUER)
    assert payload["username"] == USERNAME
    assert payload["exp"] > time.time()


def test_login_sai_username_la_401(monkeypatch):
    monkeypatch.setattr(api.time, "sleep", lambda *_: None)
    with pytest.raises(HTTPException) as e:
        api.auth_login(api.LoginIn(username="khac", password=PASSWORD))
    assert e.value.status_code == 401


def test_login_sai_password_la_401(monkeypatch):
    monkeypatch.setattr(api.time, "sleep", lambda *_: None)
    with pytest.raises(HTTPException) as e:
        api.auth_login(api.LoginIn(username=USERNAME, password="sai"))
    assert e.value.status_code == 401


def test_login_thieu_cau_hinh_la_503(monkeypatch):
    monkeypatch.delenv("AUTH_PASSWORD_HASH")
    with pytest.raises(HTTPException) as e:
        api.auth_login(api.LoginIn(username=USERNAME, password=PASSWORD))
    assert e.value.status_code == 503


def test_hash_hong_la_401_chu_khong_500(monkeypatch):
    monkeypatch.setattr(api.time, "sleep", lambda *_: None)
    monkeypatch.setenv("AUTH_PASSWORD_HASH", "khong-phai-dinh-dang")
    with pytest.raises(HTTPException) as e:
        api.auth_login(api.LoginIn(username=USERNAME, password=PASSWORD))
    assert e.value.status_code == 401
