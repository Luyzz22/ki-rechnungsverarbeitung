"""Existing HS256 sessions remain valid while alternate signatures fail closed."""

import base64
import hashlib
import hmac
import json
import secrets
import time

import pytest
import shared_auth
from fastapi import HTTPException
from modules.rechnungsverarbeitung.src.auth import jwt_auth


def _legacy_hs256(payload, key, algorithm="HS256"):
    def encode(value):
        raw = json.dumps(value, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=")

    unsigned = encode({"alg": algorithm, "typ": "JWT"}) + b"." + encode(payload)
    signature = hmac.new(key.encode(), unsigned, hashlib.sha256).digest()
    return (unsigned + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()


@pytest.fixture
def secret(monkeypatch):
    value = secrets.token_urlsafe(48)
    monkeypatch.setattr(shared_auth, "_shared_jwt_secret_cache", value)
    monkeypatch.setattr(jwt_auth, "_jwt_secret_cache", value)
    return value


def test_existing_hs256_sso_and_modular_tokens_are_compatible(secret):
    payload = {
        "sub": "42",
        "user_id": 42,
        "tenant_id": "synthetic",
        "iat": int(time.time()),
        "exp": int(time.time()) + 60,
        "type": "access",
    }
    token = _legacy_hs256(payload, secret)
    assert shared_auth.verify_sso_token(token)["user_id"] == 42
    assert jwt_auth.decode_token(token)["tenant_id"] == "synthetic"
    assert shared_auth.verify_sso_token(shared_auth.create_sso_token(42, "qa@example.invalid"))["sub"] == "42"
    assert jwt_auth.decode_token(jwt_auth.create_access_token("42", "synthetic"))["sub"] == "42"


@pytest.mark.parametrize("kind", ["expired", "wrong_key", "none", "RS256", "HS512", "tampered"])
def test_invalid_tokens_fail_closed_in_both_decoders(secret, kind):
    payload = {"sub": "42", "iat": int(time.time()) - 30, "exp": int(time.time()) + 60, "tenant_id": "synthetic"}
    if kind == "expired":
        payload["exp"] = int(time.time()) - 1
    key = secrets.token_urlsafe(48) if kind == "wrong_key" else secret
    algorithm = kind if kind in {"none", "RS256", "HS512"} else "HS256"
    token = _legacy_hs256(payload, key, algorithm)
    if kind == "tampered":
        token = token.split(".")[0] + ".e30." + token.split(".")[2]
    assert shared_auth.verify_sso_token(token) is None
    with pytest.raises(HTTPException) as error:
        jwt_auth.decode_token(token)
    assert error.value.status_code == 401
