import base64
import hashlib
import json
import time

import cbor2
import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from app.core.auth import SESSION, PENDING, AuthStore, install_auth, validate_apple_token, ISSUER
from app.core.config import Settings


def enc(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


@pytest.fixture
def protected(tmp_path):
    key = tmp_path / "apple.p8"
    key.write_bytes(ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    key.chmod(0o600)
    settings = Settings(auth_enabled=True, auth_public_origin="https://photos.example.com",
        auth_allowed_emails=["family@example.com"], auth_database_path=str(tmp_path / "auth.db"),
        apple_client_id="com.example.photos", apple_team_id="team", apple_key_id="key",
        apple_private_key_path=str(key))
    app = FastAPI()
    install_auth(app, settings)
    @app.get("/api/media/secret/stream")
    def private_photo():
        return HTMLResponse("private pixels")
    @app.get("/map/")
    def private_page():
        return HTMLResponse("private map")
    client = TestClient(app, base_url=settings.auth_public_origin)
    return app, client, settings


def pending(app, client):
    user = {"sub": "apple-subject", "email": "family@example.com"}
    value = app.state.auth_store.issue("pending", user, 300)
    client.cookies.set(PENDING, value, domain="photos.example.com", path="/")
    return user


def post(client, path, body):
    return client.post(path, json=body, headers={"Origin": "https://photos.example.com"})


def credential(private_key, data, cred_id, challenge, register, origin="https://photos.example.com", uv=True, counter=0):
    client_data = json.dumps({"type": "webauthn.create" if register else "webauthn.get",
        "challenge": challenge, "origin": origin, "crossOrigin": False}).encode()
    flags = (0x05 if uv else 0x01) | (0x40 if register else 0)
    auth = hashlib.sha256(b"photos.example.com").digest() + bytes([flags]) + counter.to_bytes(4, "big")
    if register:
        nums = private_key.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")}
        auth += bytes(16) + len(cred_id).to_bytes(2, "big") + cred_id + cbor2.dumps(cose)
        response = {"clientDataJSON": enc(client_data),
            "attestationObject": enc(cbor2.dumps({"fmt":"none", "attStmt":{}, "authData":auth}))}
    else:
        response = {"clientDataJSON":enc(client_data), "authenticatorData":enc(auth),
            "signature":enc(private_key.sign(auth + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256())))}
    return {"id":enc(cred_id), "rawId":enc(cred_id), "type":"public-key", "response":response}


def test_unauthenticated_gate_and_origin(protected):
    app, client, settings = protected
    assert client.get("/api/media/secret/stream").status_code == 401
    assert "private map" not in client.get("/map/", follow_redirects=False).text
    assert client.get("/map/", follow_redirects=False).headers["location"] == "/auth/login?next=%2Fmap%2F"
    assert client.get("/auth/login").status_code == 200
    assert client.get("/auth/login", headers={"Host": "attacker.example"}).status_code == 400
    assert client.post("/auth/passkey/options", json={}).status_code == 403
    assert post(client, "/auth/passkey/options", {}).status_code == 401
    assert client.get("/dlna/media/secret.jpg").status_code == 401


def test_real_registration_then_apple_and_passkey_login(protected):
    app, client, settings = protected
    user = pending(app, client)
    assert client.get("/api/media/secret/stream").status_code == 401
    opts = post(client, "/auth/passkey/options", {}).json()
    assert opts["register"]
    key, cred_id = ec.generate_private_key(ec.SECP256R1()), b"test-credential"
    body = {"ceremony":opts["ceremony"], "credential":credential(key, None, cred_id, opts["options"]["challenge"], True)}
    response = post(client, "/auth/passkey/verify", body)
    assert response.status_code == 200, response.text
    assert "Secure" in response.headers["set-cookie"] and "HttpOnly" in response.headers["set-cookie"]
    assert client.get("/api/media/secret/stream").text == "private pixels"
    assert client.get("/map/").headers["cache-control"] == "no-store"
    assert post(client, "/auth/passkey/verify", body).status_code == 401
    assert post(client, "/auth/logout", {}).status_code == 200  # follows to login
    assert client.get("/api/media/secret/stream").status_code == 401
    pending(app, client)
    opts = post(client, "/auth/passkey/options", {}).json()
    assert not opts["register"]
    response = post(client, "/auth/passkey/verify", {"ceremony":opts["ceremony"],
        "credential":credential(key, None, cred_id, opts["options"]["challenge"], False, counter=1)})
    assert response.status_code == 200, response.text
    assert app.state.auth_store.credentials(user["sub"])[0]["counter"] == 1


@pytest.mark.parametrize("origin,uv", [("https://evil.example",True), ("https://photos.example.com",False)])
def test_passkey_wrong_origin_or_missing_device_verification(protected, origin, uv):
    app, client, settings = protected
    pending(app, client)
    opts = post(client, "/auth/passkey/options", {}).json()
    body = {"ceremony":opts["ceremony"], "credential":credential(ec.generate_private_key(ec.SECP256R1()),
        None,b"bad",opts["options"]["challenge"],True,origin=origin,uv=uv)}
    assert post(client, "/auth/passkey/verify", body).status_code == 400
    assert post(client, "/auth/passkey/verify", body).status_code == 400
    assert client.get("/api/media/secret/stream").status_code == 401


def test_session_revocation_and_allowlist(protected):
    app, client, settings = protected
    store = app.state.auth_store
    raw = store.issue("session", {"sub":"x","email":"intruder@example.com"},300)
    client.cookies.set(SESSION,raw,domain="photos.example.com",path="/")
    assert client.get("/api/media/secret/stream").status_code == 401
    raw = store.issue("session", {"sub":"x","email":"family@example.com"},300)
    client.cookies.set(SESSION,raw,domain="photos.example.com",path="/")
    assert client.get("/api/media/secret/stream").status_code == 200
    store.revoke(raw)
    assert client.get("/api/media/secret/stream").status_code == 401
    raw = store.issue("session",{},-1)
    assert store.read(raw,"session") is None
    raw = store.issue("apple",{},300)
    assert store.read(raw,"apple",True) == {}
    assert store.read(raw,"apple",True) is None


def test_apple_signature_nonce_issuer_audience_and_allowlist(protected):
    _, _, settings = protected
    key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk["kid"] = "test"
    now = int(time.time())
    claims = dict(iss=ISSUER,aud=settings.apple_client_id,iat=now,exp=now+300,
                  sub="owner",nonce="nonce",email="family@example.com",email_verified=True)
    def token(c):
        return jwt.encode(c,key,algorithm="RS256",headers={"kid":"test"})
    assert validate_apple_token(token(claims),{"keys":[jwk]},settings,"nonce")["sub"] == "owner"
    for field, value in [("nonce","wrong"),("iss","https://evil.example"),("aud","wrong"),
                         ("email","intruder@example.com"),("email_verified",False),("exp",now-100)]:
        with pytest.raises((ValueError,jwt.PyJWTError)):
            validate_apple_token(token({**claims,field:value}),{"keys":[jwk]},settings,"nonce")


def test_missing_config_fails_closed(tmp_path):
    with pytest.raises(ValueError):
        install_auth(FastAPI(), Settings(auth_enabled=True))


def test_signin_state_and_request_size(protected):
    app, client, _ = protected
    assert client.post("/auth/apple/callback", data={"state":"forged","code":"code"}).status_code == 400
    assert post(client, "/auth/passkey/options", {"padding":"x"*66000}).status_code == 413
    assert client.get("/auth/status").json() == {"enabled": True}

def test_redirect_and_security_headers(protected):
    from app.core.auth import return_path
    _, client, _ = protected
    for value in ["https://evil.example", "//evil.example"]:
        assert return_path(value) == "/"
    response = client.get("/auth/login")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert return_path("/map/?view=city") == "/map/?view=city"
