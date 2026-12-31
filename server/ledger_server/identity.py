"""Sign-in providers: an identity (Apple ID, Google account, email address) proves who the person is, so any device
they sign in on gets a session for the same player.

A provider turns the credential a client sends into a stable subject id, or refuses it:

    apple   {"idToken": "<JWT from Sign in with Apple>", "nonce"?}          LEDGER_APPLE_AUDIENCES  (bundle / services ids)
    google  {"idToken": "<JWT from Google Sign-In>", "nonce"?}              LEDGER_GOOGLE_AUDIENCES (OAuth client ids)
    email   {"email", "code"}: the code is sent by POST /auth/email/code    LEDGER_SMTP_HOST ... (see Mailers)
    dev     {"subject": "<anything>"}: trusts the client, for tests only    LEDGER_DEV_IDENTITIES=1

A provider without its settings is off: clients see the enabled ones in GET /auth/providers.
Another provider (Google Play Games, Steam, Game Center...) is one more class with a `verify(credential)` method.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import smtplib
import threading
import time
import urllib.request
from email.message import EmailMessage


class IdentityError(Exception):
    """The credential does not prove the identity (HTTP 401), or the request is wrong (status given)."""

    def __init__(self, reason, status=401):
        super().__init__(reason)
        self.reason, self.status = reason, status


class Identity:
    def __init__(self, provider, subject, display=None):
        self.provider, self.subject, self.display = provider, subject, display


# ---- ID tokens (OpenID Connect JWTs signed with RS256): Apple and Google ----

SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def b64url(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def rsa_sha256_verify(n, e, message, signature):
    """RSASSA-PKCS1-v1_5 with SHA-256 (JWT "RS256"): only the public key operation is needed to verify."""
    size = (n.bit_length() + 7) // 8
    if len(signature) != size or size < 256:  # at least 2048 bit keys
        return False
    value = int.from_bytes(signature, "big")
    if value >= n:
        return False
    decoded = pow(value, e, n).to_bytes(size, "big")
    digest = SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return hmac.compare_digest(decoded, expected)


class Jwks:
    """The provider's public keys, fetched from its URL and cached; fetched again for an unknown key id
    (providers rotate keys), at most once a minute."""

    def __init__(self, url=None, keys=None, ttl_s=3600):
        self.url, self.ttl_s, self.lock = url, ttl_s, threading.Lock()
        self.keys, self.fetched_at = {}, 0.0
        if keys is not None:  # fixed keys (tests)
            self.keys, self.fetched_at, self.url = self._parse(keys), float("inf"), None

    @staticmethod
    def _parse(jwks):
        keys = {}
        for key in jwks.get("keys", []):
            if key.get("kty") == "RSA" and key.get("kid") and key.get("use", "sig") == "sig":
                keys[key["kid"]] = (int.from_bytes(b64url(key["n"]), "big"), int.from_bytes(b64url(key["e"]), "big"))
        return keys

    def get(self, kid):
        with self.lock:
            stale = time.time() - self.fetched_at > self.ttl_s
            unknown = kid not in self.keys and time.time() - self.fetched_at > 60
            if self.url and (stale or unknown):
                try:
                    with urllib.request.urlopen(self.url, timeout=10) as response:
                        self.keys, self.fetched_at = self._parse(json.loads(response.read())), time.time()
                except Exception as e:
                    if not self.keys:
                        raise IdentityError(f"cannot fetch the provider's keys: {e}", 503)
            return self.keys.get(kid)


class IdTokenProvider:
    """Verifies an ID token: RS256 signature by the provider's key, issuer, audience (this game), expiry."""

    def __init__(self, name, issuers, audiences, jwks, leeway_s=60, max_age_s=24 * 3600):
        self.name, self.issuers, self.audiences, self.jwks = name, set(issuers), set(audiences), jwks
        self.leeway_s, self.max_age_s = leeway_s, max_age_s

    def verify(self, credential):
        token = credential.get("idToken") if isinstance(credential, dict) else None
        if not isinstance(token, str) or token.count(".") != 2 or len(token) > 16384:
            raise IdentityError("expected {\"idToken\": \"<JWT>\"}", 400)
        head, body, sig = token.split(".")
        try:
            header, claims, signature = json.loads(b64url(head)), json.loads(b64url(body)), b64url(sig)
        except ValueError:
            raise IdentityError("the ID token is not a JWT", 400)
        if not isinstance(header, dict) or not isinstance(claims, dict):
            raise IdentityError("the ID token is not a JWT", 400)
        if header.get("alg") != "RS256":
            raise IdentityError("the ID token must be signed with RS256")
        key = self.jwks.get(header.get("kid"))
        if key is None or not rsa_sha256_verify(key[0], key[1], f"{head}.{body}".encode(), signature):
            raise IdentityError("the ID token signature is not the provider's")
        if claims.get("iss") not in self.issuers:
            raise IdentityError("the ID token is from another issuer")
        audience = claims.get("aud")
        if not (set(audience) if isinstance(audience, list) else {audience}) & self.audiences:
            raise IdentityError("the ID token is for another app")
        now = time.time()
        exp, iat = claims.get("exp"), claims.get("iat", now)
        if not isinstance(exp, (int, float)) or exp + self.leeway_s < now:
            raise IdentityError("the ID token expired")
        if not isinstance(iat, (int, float)) or iat - self.leeway_s > now or now - iat > self.max_age_s:
            raise IdentityError("the ID token is too old or from the future")
        if "nonce" in credential and not self._nonce_ok(credential["nonce"], claims.get("nonce")):
            raise IdentityError("the ID token is for another sign-in (nonce)")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject:
            raise IdentityError("the ID token has no subject")
        email = claims.get("email") if claims.get("email_verified") in (True, "true") else None
        return Identity(self.name, subject, email)

    @staticmethod
    def _nonce_ok(nonce, claim):
        # Apple puts the SHA-256 hex of the client's nonce in the token, Google the nonce itself
        if not isinstance(nonce, str) or not isinstance(claim, str):
            return False
        return hmac.compare_digest(claim, nonce) or hmac.compare_digest(claim, hashlib.sha256(nonce.encode()).hexdigest())


def apple_provider(audiences, jwks=None):
    return IdTokenProvider("apple", ["https://appleid.apple.com"], audiences, jwks or Jwks("https://appleid.apple.com/auth/keys"))


def google_provider(audiences, jwks=None):
    return IdTokenProvider("google", ["accounts.google.com", "https://accounts.google.com"], audiences,
                           jwks or Jwks("https://www.googleapis.com/oauth2/v3/certs"))


# ---- email: a one-time code sent to the address ----

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


def normalize_email(email):
    if not isinstance(email, str) or len(email) > 254:
        raise IdentityError("expected an email address", 400)
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise IdentityError("expected an email address", 400)
    return email


class SmtpMailer:
    def __init__(self, host, port, user, password, sender, starttls=True):
        self.host, self.port, self.user, self.password, self.sender, self.starttls = host, port, user, password, sender, starttls

    def send_code(self, email, code):
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self.sender, email, f"Your sign-in code: {code}"
        message.set_content(f"Your sign-in code is {code}. It expires in 10 minutes.\n"
                            "If you did not ask for it, ignore this email.")
        with smtplib.SMTP(self.host, self.port, timeout=15) as smtp:
            if self.starttls:
                smtp.starttls()
            if self.user:
                smtp.login(self.user, self.password)
            smtp.send_message(message)
        return {}


class DevMailer:
    """Sends nothing: the code is in the reply. Only with LEDGER_DEV_IDENTITIES=1 (tests)."""

    def send_code(self, email, code):
        return {"devCode": code}


class EmailProvider:
    """POST /auth/email/code sends a 6 digit code; the credential {"email", "code"} proves the address.
    A code lives 10 minutes and allows 5 tries; a new code at most every 30 seconds and 10 times a day per address."""

    name = "email"
    CODE_TTL_S, MAX_TRIES, RESEND_S, MAX_CODES_PER_DAY = 600, 5, 30, 10

    def __init__(self, redis_client, mailer, prefix="ledger:"):
        self.redis, self.mailer, self.prefix = redis_client, mailer, prefix

    def _key(self, email):
        return f"{self.prefix}email-code:{hashlib.sha256(email.encode()).hexdigest()}"

    def send_code(self, email):
        email = normalize_email(email)
        if not self.redis.set(self._key(email) + ":sent", "1", nx=True, ex=self.RESEND_S):
            raise IdentityError("a code was sent a moment ago, wait before asking again", 429)
        # with 5 tries per code, this caps guessing at 50 tries a day per address (and stops mail bombing)
        sent_today = self.redis.incr(self._key(email) + ":day")
        if sent_today == 1:
            self.redis.expire(self._key(email) + ":day", 24 * 3600)
        if sent_today > self.MAX_CODES_PER_DAY:
            raise IdentityError("too many codes for this address today", 429)
        code = f"{secrets.randbelow(10 ** 6):06d}"
        self.redis.set(self._key(email), json.dumps({"code": hashlib.sha256(code.encode()).hexdigest(), "tries": 0}),
                       ex=self.CODE_TTL_S)
        try:
            extra = self.mailer.send_code(email, code)
        except Exception as e:
            self.redis.delete(self._key(email), self._key(email) + ":sent")
            raise IdentityError(f"the email could not be sent: {e}", 503)
        return {"status": "sent", "expiresInS": self.CODE_TTL_S, **extra}

    def verify(self, credential):
        if not isinstance(credential, dict) or not isinstance(credential.get("code"), str):
            raise IdentityError("expected {\"email\", \"code\"}", 400)
        from redis import WatchError

        email = normalize_email(credential.get("email"))
        key = self._key(email)
        with self.redis.pipeline() as pipe:
            while True:
                try:
                    pipe.watch(key)
                    text = pipe.get(key)
                    if text is None:
                        pipe.unwatch()
                        raise IdentityError("no valid code for this address: ask for a new one")
                    entry = json.loads(text)
                    good = hmac.compare_digest(entry["code"], hashlib.sha256(credential["code"].encode()).hexdigest())
                    pipe.multi()
                    if good or entry["tries"] + 1 >= self.MAX_TRIES:
                        pipe.delete(key)  # single use; too many wrong tries burn the code
                    else:
                        pipe.set(key, json.dumps({**entry, "tries": entry["tries"] + 1}), keepttl=True)
                    pipe.execute()
                    break
                except WatchError:
                    continue
        if not good:
            raise IdentityError("wrong code")
        return Identity(self.name, email, email)


# ---- tests ----

class DevProvider:
    """Trusts whatever subject the client sends. Never enable it on a real server."""

    name = "dev"

    def verify(self, credential):
        subject = credential.get("subject") if isinstance(credential, dict) else None
        if not isinstance(subject, str) or not 0 < len(subject) <= 200:
            raise IdentityError("expected {\"subject\": \"...\"}", 400)
        return Identity(self.name, subject, credential.get("display"))


class Identities:
    """The enabled providers."""

    def __init__(self, providers=()):
        self.providers = {p.name: p for p in providers}

    def names(self):
        return sorted(self.providers)

    def get(self, name):
        provider = self.providers.get(name)
        if provider is None:
            raise IdentityError(f"sign-in with {name!r} is not enabled on this server", 404)
        return provider

    def verify(self, name, credential):
        return self.get(name).verify(credential)


def from_settings(redis_client, apple_audiences="", google_audiences="", smtp_host="", smtp_port=587, smtp_user="", smtp_password="",
                  email_from="", smtp_starttls=True, dev=False, log=print):
    """The providers the settings enable (see __main__.py)."""
    split = lambda text: [a.strip() for a in text.split(",") if a.strip()]
    providers = []
    if split(apple_audiences):
        providers.append(apple_provider(split(apple_audiences)))
    if split(google_audiences):
        providers.append(google_provider(split(google_audiences)))
    if smtp_host:
        providers.append(EmailProvider(redis_client, SmtpMailer(smtp_host, smtp_port, smtp_user, smtp_password, email_from, smtp_starttls)))
    elif dev:
        providers.append(EmailProvider(redis_client, DevMailer()))
    if dev:
        providers.append(DevProvider())
        log("[server] WARNING: LEDGER_DEV_IDENTITIES is on: anyone can sign in as anyone (tests only)")
    return Identities(providers)
