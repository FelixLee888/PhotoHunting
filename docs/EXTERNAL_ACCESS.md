# Private internet access

PhotoHunting supports an opt-in private mode. Every new session requires an approved Apple account and a user-verified passkey. Approval is controlled by the server email allowlist. Enrollment happens after Apple sign-in. Later sessions require the registered passkey.

The live LAN installation remains unauthenticated until AUTH_ENABLED=true is configured. Do not forward an unauthenticated deployment to the internet. Private mode fails startup when its configuration is missing.

## QNAP and the public address

Use one stable HTTPS origin dedicated to PhotoHunting. Confirm the hostname shown after any QNAP redirects. Passkeys are bound to that hostname. A qlink.to launch link alone does not establish the final PhotoHunting origin.

PhotoHunting currently runs on the Mac Studio. The NAS reverse proxy must forward the entire website to its backend at port 8000, preserving the public Host header. Only that protected backend serves the public site. Do not separately publish port 3000, exported frontend files, original photo directories, Qdrant, or NAS administration. Restrict direct backend access to the proxy and trusted local administration.

Private mode applies to LAN access too. DLNA advertising is disabled. Public ingest and analysis write operations are blocked. Existing workers and scanners need a separate isolated internal deployment or scoped service authentication before the production backend switches to private mode.

QNAP distinguishes DDNS and reverse proxy configuration from the myQNAPcloud Link relay. Verify that the selected service supports a dedicated HTTPS website, Apple callback POSTs, cookies, and passkeys before publishing.

See [QNAP reverse proxy configuration](https://www.qnap.com/en/how-to/tutorial/article/how-to-use-reverse-proxy-to-improve-secure-remote-connections) and [NAS security guidance](https://www.qnap.com/en/how-to/faq/article/what-is-the-best-practice-for-enhancing-nas-security).

## Apple setup

Configure an Apple Services ID associated with a Sign in with Apple-enabled primary App ID. Register the exact domain and the return URL https://PUBLIC_HOST/auth/apple/callback.

Create an Apple Sign in private key. Save its .p8 file outside the repository with permissions 600. Configure the backend environment with the following values.

    AUTH_ENABLED=true
    AUTH_PUBLIC_ORIGIN=https://PUBLIC_HOST
    AUTH_ALLOWED_EMAILS=["owner@example.com","family@example.com"]
    AUTH_DATABASE_PATH=/absolute/private/path/auth.db
    AUTH_SESSION_SECONDS=3600
    APPLE_CLIENT_ID=your.services.id
    APPLE_TEAM_ID=your_team_id
    APPLE_KEY_ID=your_key_id
    APPLE_PRIVATE_KEY_PATH=/absolute/private/path/AuthKey.p8

The origin has no trailing slash or path. Use the actual verified email returned by Apple. Hide My Email may return a private relay address which must be approved. There is no open registration.

See [Apple web configuration](https://developer.apple.com/help/account/capabilities/configure-sign-in-with-apple-for-the-web).

Restart the backend after setting the environment. Configure a 64 KiB edge request-body limit for /auth/, edge rate limiting, and no caching of authenticated data. Preserve Host. If Uvicorn proxy headers are enabled, trust only the actual proxy IP. Never trust every internet client.

## Family sign-in

Open the public HTTPS URL, continue with an approved Apple account, then create a passkey on the first visit. Later visits require Apple sign-in and that passkey. Account & sign out is available in photo navigation and at /auth/account.

Sessions expire after one hour by default. Sign-out revokes the server-side session. Cookies are Secure, HttpOnly, host-only, and SameSite Strict. Apple's short-lived state cookie uses SameSite None for the cross-site form callback. Challenges expire, are single-use, and are tied to the pending Apple session. WebAuthn verifies the exact origin, relying-party hostname, signature, and device user verification.

An iCloud passkey and Apple sign-in may share the same account recovery boundary. They are not two fully independent accounts. WebAuthn supports device PIN verification as well as biometrics.

## Administration and recovery

Keep auth.db on private local storage and back it up securely with the Apple configuration. It stores public keys, counters, and hashed random session identifiers. Private passkey keys remain in authenticators.

Remove an email from AUTH_ALLOWED_EMAILS and restart to revoke access, including existing sessions.

Lost passkeys have no internet password-reset bypass. An administrator can stop the backend, back up auth.db, delete that person's credentials and session records, then restart. The next approved Apple sign-in can enroll a new passkey. Verify identity before recovery. This version enrolls one passkey per Apple subject.

## Verification before publishing

Regression tests cover real signed WebAuthn registration and authentication, wrong origins, missing user verification, Apple token issuer/audience/nonce validation, unapproved accounts, revocation, replay rejection, and anonymous original-media denial.

Live Apple authorization, physical-device enrollment, QNAP forwarding, and an outside-network test still require the actual domain and Apple credentials. Public access has not been activated. The implementation has not had an independent security audit.
