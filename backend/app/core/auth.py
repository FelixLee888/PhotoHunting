"""Private-library authentication. No network or subnet authentication bypass."""
from __future__ import annotations
import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware
from webauthn import (generate_authentication_options, generate_registration_options,
    options_to_json, verify_authentication_response, verify_registration_response)
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria,
    ResidentKeyRequirement, UserVerificationRequirement, PublicKeyCredentialDescriptor)

SESSION = "__Host-ph-session"
PENDING = "__Host-ph-pending"
STATE = "__Host-ph-apple"
ISSUER = "https://appleid.apple.com"
SAFE = {"GET", "HEAD", "OPTIONS"}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class AuthStore:
    def __init__(self, path):
        path = Path(path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tokens (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, data TEXT NOT NULL, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS credentials (
                    id TEXT PRIMARY KEY, subject TEXT NOT NULL, email TEXT NOT NULL,
                    public_key TEXT NOT NULL, counter INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS limits (
                    id TEXT PRIMARY KEY, count INTEGER NOT NULL, expires INTEGER NOT NULL);
            """)
        path.chmod(0o600)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def issue(self, kind, data, ttl):
        raw = secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute("DELETE FROM tokens WHERE expires <= ?", (int(time.time()),))
            db.execute("INSERT INTO tokens VALUES (?, ?, ?, ?)",
                       (digest(raw), kind, json.dumps(data), int(time.time()) + ttl))
        return raw

    def read(self, raw, kind, consume=False):
        if not raw:
            return None
        with self.db() as db:
            row = db.execute("SELECT * FROM tokens WHERE id=? AND kind=? AND expires>?",
                             (digest(raw), kind, int(time.time()))).fetchone()
            if row and consume:
                db.execute("DELETE FROM tokens WHERE id=?", (digest(raw),))
        return json.loads(row["data"]) if row else None

    def credentials(self, subject):
        with self.db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM credentials WHERE subject=?", (subject,))]

    def revoke(self, raw):
        with self.db() as db:
            db.execute("DELETE FROM tokens WHERE id=?", (digest(raw or ""),))

    def rate(self, address):
        now = int(time.time())
        key = digest(f"{address}:{now // 60}")
        with self.db() as db:
            db.execute("DELETE FROM limits WHERE expires <= ?", (now,))
            db.execute("INSERT INTO limits VALUES (?,1,?) ON CONFLICT(id) DO UPDATE SET count=count+1", (key, now+120))
            return db.execute("SELECT count FROM limits WHERE id=?", (key,)).fetchone()[0] <= 40


def validate_config(settings):
    origin = urlsplit(settings.auth_public_origin)
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password
        or origin.path or origin.query or origin.fragment):
        raise ValueError("AUTH_PUBLIC_ORIGIN must be an HTTPS origin without a trailing slash or path")
    if not settings.auth_allowed_emails:
        raise ValueError("AUTH_ALLOWED_EMAILS must list approved Apple account emails")
    if not all((settings.apple_client_id, settings.apple_team_id, settings.apple_key_id,
                settings.apple_private_key_path)):
        raise ValueError("Apple Services ID, Team ID, Key ID and private key path are required")
    key_path = Path(settings.apple_private_key_path).expanduser()
    if not key_path.is_file():
        raise ValueError("Apple private key file is missing")
    if key_path.stat().st_mode & 0o077:
        raise ValueError("Apple private key permissions must be 600")
    return origin


def cookie(response, name, value, ttl, same="strict"):
    response.set_cookie(name, value, max_age=ttl, path="/", secure=True,
                        httponly=True, samesite=same)


def identity(request, kind="session"):
    settings, store = request.app.state.auth_settings, request.app.state.auth_store
    user = store.read(request.cookies.get(SESSION if kind == "session" else PENDING), kind)
    if not user or user.get("email") not in [e.lower() for e in settings.auth_allowed_emails]:
        raise HTTPException(401, "Sign in again")
    return user


def install_auth(app, settings):
    app.add_api_route("/auth/status", lambda: {"enabled": settings.auth_enabled}, include_in_schema=False)
    if not settings.auth_enabled:
        return
    origin = validate_config(settings)
    store = AuthStore(settings.auth_database_path)
    app.state.auth_settings, app.state.auth_store = settings, store
    app.add_middleware(PrivateLibraryMiddleware, settings=settings, store=store)
    app.include_router(router)


class PrivateLibraryMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, settings, store):
        super().__init__(app)
        self.settings, self.store = settings, store

    async def dispatch(self, request, call_next):
        origin = self.settings.auth_public_origin
        # The reverse proxy must preserve Host. Forwarded headers never grant access.
        if request.headers.get("host", "").lower() != urlsplit(origin).netloc.lower():
            return JSONResponse({"detail": "Unrecognized host"}, status_code=400)
        path = request.url.path
        if request.method not in SAFE and path != "/auth/apple/callback":
            if request.headers.get("origin") != origin:
                return JSONResponse({"detail": "Invalid request origin"}, status_code=403)
        public = path in {"/auth/login", "/auth/apple/start", "/auth/apple/callback",
                          "/auth/passkey", "/auth/passkey/options", "/auth/passkey/verify",
                          "/auth/client.js", "/auth/status"}
        if path.startswith("/auth/") and not self.store.rate(request.client.host if request.client else "unknown"):
            return JSONResponse({"detail": "Too many attempts. Try again shortly."}, status_code=429)
        if not public:
            try:
                identity(request)
            except HTTPException:
                if path.startswith(("/api", "/dlna", "/docs", "/openapi")):
                    return JSONResponse({"detail": "Authentication required"}, status_code=401)
                return RedirectResponse("/auth/login?" + urlencode({"next": request.url.path + ("?" + request.url.query if request.url.query else "")}), status_code=303)
            if path.startswith(("/dlna", "/api/ingest", "/api/analysis")) and request.method not in SAFE:
                return JSONResponse({"detail": "Administration is unavailable through public access"}, status_code=403)
        if path.startswith("/auth/") and request.method not in SAFE:
            total = 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > 65536:
                    return JSONResponse({"detail": "Request too large"}, status_code=413)
                # Starlette caches body() for downstream middleware consumers.
                if not hasattr(request, "_body"):
                    request._body = b""
                request._body += chunk
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if path.startswith("/auth/"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response


router = APIRouter(prefix="/auth", include_in_schema=False)


def page(title, body):
    return HTMLResponse(f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · Photo Hunting</title>
<style>html{{color-scheme:dark;font:16px system-ui;background:#141416;color:#eee}}
body{{max-width:420px;margin:12vh auto;padding:24px}}h1{{font-weight:500}}
a,button{{display:block;padding:16px;border-radius:24px;background:#eee;color:#111;text-align:center;
text-decoration:none;border:0;width:100%;box-sizing:border-box;font:inherit;margin:20px 0;cursor:pointer}}
p{{line-height:1.6;color:#bbb}}button:disabled{{opacity:.5}}</style>
<h1>{title}</h1>{body}</html>""")


def return_path(value):
    value = value or "/"
    if not value.startswith("/") or value.startswith("//") or "\\" in value or any(ord(c) < 32 for c in value):
        return "/"
    return value

@router.get("/login")
def login(request: Request):
    query = urlencode({"next": return_path(request.query_params.get("next"))})
    return page("Your photos, protected", '<p>Sign in with an approved Apple account, then verify your passkey.</p><a href="/auth/apple/start?' + query + '">Continue with Apple</a>')


@router.get("/apple/start")
def apple_start(request: Request):
    s, store = request.app.state.auth_settings, request.app.state.auth_store
    nonce = secrets.token_urlsafe(32)
    state = store.issue("apple", {"nonce": nonce, "return_to": return_path(request.query_params.get("next"))}, 300)
    response = RedirectResponse(ISSUER + "/auth/authorize?" + urlencode({
        "client_id": s.apple_client_id, "redirect_uri": s.auth_public_origin + "/auth/apple/callback",
        "response_type": "code", "response_mode": "form_post", "scope": "email",
        "state": state, "nonce": nonce}), status_code=303)
    cookie(response, STATE, state, 300, "none")
    return response


def validate_apple_token(token, jwks, settings, nonce):
    header = jwt.get_unverified_header(token)
    if header.get("alg") != "RS256":
        raise ValueError("Unexpected token algorithm")
    key = next(jwt.PyJWK.from_dict(k).key for k in jwks["keys"] if k["kid"] == header.get("kid") and k.get("kty") == "RSA")
    claims = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER,
                        audience=settings.apple_client_id,
                        options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce", "email"]})
    if not hmac.compare_digest(str(claims["nonce"]), nonce) or claims.get("email_verified") not in (True, "true"):
        raise ValueError("Unverified Apple identity")
    email = claims["email"].lower()
    if email not in [e.lower() for e in settings.auth_allowed_emails]:
        raise ValueError("Account is not invited")
    return {"sub": claims["sub"], "email": email}


@router.post("/apple/callback")
async def apple_callback(request: Request):
    s, store = request.app.state.auth_settings, request.app.state.auth_store
    form = await request.form()
    state = str(form.get("state", ""))
    if not state or not hmac.compare_digest(state, request.cookies.get(STATE, "")):
        raise HTTPException(400, "Invalid sign-in state")
    flow = store.read(state, "apple", consume=True)
    if not flow or not form.get("code"):
        raise HTTPException(400, "Sign-in expired or cancelled")
    now = int(time.time())
    secret = jwt.encode({"iss": s.apple_team_id, "iat": now, "exp": now+300,
                         "aud": ISSUER, "sub": s.apple_client_id},
                        Path(s.apple_private_key_path).expanduser().read_text(), algorithm="ES256",
                        headers={"kid": s.apple_key_id})
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            result = await client.post(ISSUER + "/auth/token", data={
                "client_id": s.apple_client_id, "client_secret": secret,
                "code": str(form["code"]), "grant_type": "authorization_code",
                "redirect_uri": s.auth_public_origin + "/auth/apple/callback"})
            result.raise_for_status()
            keys = await client.get(ISSUER + "/auth/keys")
            keys.raise_for_status()
        user = validate_apple_token(result.json()["id_token"], keys.json(), s, flow["nonce"])
        user["return_to"] = flow.get("return_to", "/")
    except (ValueError, KeyError, StopIteration, jwt.PyJWTError, httpx.HTTPError):
        raise HTTPException(403, "Apple sign-in could not be verified") from None
    response = RedirectResponse("/auth/passkey", status_code=303)
    cookie(response, PENDING, store.issue("pending", user, 300), 300)
    response.delete_cookie(STATE, path="/", secure=True, httponly=True, samesite="none")
    return response


@router.get("/passkey")
def passkey_page(request: Request):
    identity(request, "pending")
    return page("Verify your passkey", '<p id="message">Use Face ID, Touch ID, a device PIN, or a security key. On your first visit you’ll create a passkey.</p><button id="passkey">Continue with passkey</button><a href="/auth/login">Start again</a><script src="/auth/client.js" defer></script>')


@router.post("/passkey/options")
def passkey_options(request: Request):
    user = identity(request, "pending")
    s, store = request.app.state.auth_settings, request.app.state.auth_store
    creds = store.credentials(user["sub"])
    rp_id = urlsplit(s.auth_public_origin).hostname
    if not creds:
        options = generate_registration_options(
            rp_id=rp_id, rp_name="Photo Hunting", user_name=user["email"],
            user_id=hashlib.sha256(user["sub"].encode()).digest(),
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.REQUIRED))
    else:
        options = generate_authentication_options(rp_id=rp_id,
            allow_credentials=[PublicKeyCredentialDescriptor(id=base64.urlsafe_b64decode(c["id"]+"===")) for c in creds],
            user_verification=UserVerificationRequirement.REQUIRED)
    ceremony = store.issue("ceremony", {"challenge": base64.urlsafe_b64encode(options.challenge).decode(),
        "sub": user["sub"], "pending": digest(request.cookies[PENDING]), "register": not creds}, 120)
    return {"options": json.loads(options_to_json(options)), "ceremony": ceremony, "register": not creds}


@router.post("/passkey/verify")
async def passkey_verify(request: Request):
    user = identity(request, "pending")
    s, store = request.app.state.auth_settings, request.app.state.auth_store
    body = await request.json()
    flow = store.read(body.get("ceremony"), "ceremony", consume=True)
    if not flow or flow["sub"] != user["sub"] or flow["pending"] != digest(request.cookies[PENDING]):
        raise HTTPException(400, "Passkey challenge expired. Try again.")
    try:
        credential = body["credential"]
        params = dict(credential=credential,
            expected_challenge=base64.urlsafe_b64decode(flow["challenge"]),
            expected_rp_id=urlsplit(s.auth_public_origin).hostname,
            expected_origin=s.auth_public_origin, require_user_verification=True)
        if flow["register"]:
            verified = verify_registration_response(**params)
            with store.db() as db:
                if db.execute("SELECT 1 FROM credentials WHERE subject=?", (user["sub"],)).fetchone():
                    raise ValueError("Passkey already enrolled")
                db.execute("INSERT INTO credentials VALUES (?,?,?,?,?)",
                    (base64.urlsafe_b64encode(verified.credential_id).decode().rstrip("="),
                     user["sub"], user["email"], base64.b64encode(verified.credential_public_key).decode(), verified.sign_count))
        else:
            cred = next(c for c in store.credentials(user["sub"]) if c["id"] == credential["id"])
            verify = verify_authentication_response(**params,
                credential_public_key=base64.b64decode(cred["public_key"]),
                credential_current_sign_count=cred["counter"])
            with store.db() as db:
                changed = db.execute("UPDATE credentials SET counter=? WHERE id=? AND counter=?",
                    (verify.new_sign_count, cred["id"], cred["counter"])).rowcount
                if not changed:
                    raise ValueError("Credential changed")
    except Exception:
        raise HTTPException(400, "Passkey verification failed. Start again.") from None
    # Promotion consumes the Apple-authenticated pending session exactly once.
    if not store.read(request.cookies[PENDING], "pending", consume=True):
        raise HTTPException(401, "Sign in again")
    store.revoke(request.cookies.get(SESSION))
    response = JSONResponse({"ok": True, "redirect": return_path(user.get("return_to"))})
    cookie(response, SESSION, store.issue("session", user, s.auth_session_seconds), s.auth_session_seconds)
    response.delete_cookie(PENDING, path="/", secure=True, httponly=True)
    return response


@router.post("/logout")
def logout(request: Request):
    store = request.app.state.auth_store
    store.revoke(request.cookies.get(SESSION))
    store.revoke(request.cookies.get(PENDING))
    response = RedirectResponse("/auth/login", status_code=303)
    response.delete_cookie(SESSION, path="/", secure=True, httponly=True)
    response.delete_cookie(PENDING, path="/", secure=True, httponly=True)
    return response


@router.get("/account")
def account():
    return page("Account security", '<p>Apple sign-in and passkey verification are required for this session.</p><a href="/">Your photos</a><form action="/auth/logout" method="post"><button>Sign out</button></form>')


@router.get("/client.js")
def auth_client():
    return Response(CLIENT_JS, media_type="application/javascript")


CLIENT_JS = """
const decode = s => Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')), c => c.charCodeAt(0));
const encode = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\\+/g,'-').replace(/\\//g,'_').replace(/=+$/,'');
async function post(path, data) {
  const r = await fetch(path, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data) });
  if (!r.ok) { const e=await r.json(); throw Error(e.detail || 'Sign-in failed. Start again.'); }
  return r.json();
}
document.getElementById('passkey').onclick = async function() {
  this.disabled=true;
  try {
    if (!window.PublicKeyCredential || !window.isSecureContext) throw Error('Passkeys require HTTPS and a supported browser.');
    const data=await post('/auth/passkey/options', {});
    const options=data.options;
    options.challenge=decode(options.challenge);
    if (options.user) options.user.id=decode(options.user.id);
    for (const key of ['allowCredentials','excludeCredentials'])
      if (options[key]) options[key]=options[key].map(c=>({...c,id:decode(c.id)}));
    const credential=await navigator.credentials[data.register ? 'create' : 'get']({publicKey:options});
    const response={clientDataJSON:encode(credential.response.clientDataJSON)};
    for (const field of ['attestationObject','authenticatorData','signature','userHandle'])
      if (credential.response[field]) response[field]=encode(credential.response[field]);
    if (credential.response.getTransports) response.transports=credential.response.getTransports();
    const verified=await post('/auth/passkey/verify', {ceremony:data.ceremony,
      credential:{id:credential.id,rawId:encode(credential.rawId),type:credential.type,
        response,clientExtensionResults:credential.getClientExtensionResults()}});
    location.replace(verified.redirect);
  } catch(e) { document.getElementById('message').textContent=e.message; this.disabled=false; }
};
"""
