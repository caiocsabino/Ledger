"""Offline unit test (no Docker): ID token verification for Sign in with Apple / Google. Tokens are signed here
with a test key (the `cryptography` package), the server verifies them with its own RS256 code.

    python test_identity.py
"""

import base64
import hashlib
import json
import os
import sys
import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from ledger_server.identity import IdentityError, Jwks, apple_provider, google_provider  # noqa: E402

FAILURES = []


def check(name, condition, detail=""):
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  {detail}"), flush=True)
    if not condition:
        FAILURES.append(name)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwk(key, kid):
    numbers = key.public_key().public_numbers()
    to_bytes = lambda n: n.to_bytes((n.bit_length() + 7) // 8, "big")
    return {"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256", "n": b64(to_bytes(numbers.n)), "e": b64(to_bytes(numbers.e))}


def jwt(key, kid, claims, alg="RS256"):
    head = b64(json.dumps({"alg": alg, "kid": kid}).encode())
    body = b64(json.dumps(claims).encode())
    signature = key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{head}.{body}.{b64(signature)}"


def refused(provider, credential, contains):
    try:
        provider.verify(credential)
    except IdentityError as e:
        return contains in e.reason
    return False


def test_id_tokens():
    print("-- ID tokens")
    key, other = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
    jwks = Jwks(keys={"keys": [jwk(key, "k1")]})
    apple = apple_provider(["com.example.ledger"], jwks)
    google = google_provider(["123.apps.googleusercontent.com"], jwks)
    now = int(time.time())
    claims = {"iss": "https://appleid.apple.com", "aud": "com.example.ledger", "sub": "001234.abcd", "iat": now, "exp": now + 600,
              "email": "p@example.com", "email_verified": "true", "nonce": hashlib.sha256(b"n-1").hexdigest()}

    identity = apple.verify({"idToken": jwt(key, "k1", claims)})
    check("a valid Apple ID token gives its subject", (identity.provider, identity.subject, identity.display)
          == ("apple", "001234.abcd", "p@example.com"))
    check("Apple's hashed nonce is accepted", apple.verify({"idToken": jwt(key, "k1", claims), "nonce": "n-1"}).subject == "001234.abcd")
    check("another nonce is refused", refused(apple, {"idToken": jwt(key, "k1", claims), "nonce": "n-2"}, "nonce"))
    check("a token for another app is refused", refused(apple, {"idToken": jwt(key, "k1", {**claims, "aud": "com.evil"})}, "another app"))
    check("a token from another issuer is refused", refused(apple, {"idToken": jwt(key, "k1", {**claims, "iss": "https://evil"})}, "issuer"))
    check("an expired token is refused", refused(apple, {"idToken": jwt(key, "k1", {**claims, "exp": now - 3600})}, "expired"))
    check("a token signed by another key is refused", refused(apple, {"idToken": jwt(other, "k1", claims)}, "signature"))
    check("a token with an unknown key id is refused", refused(apple, {"idToken": jwt(key, "k9", claims)}, "signature"))
    token = jwt(key, "k1", claims)
    head, body, sig = token.split(".")
    forged = b64(json.dumps({**claims, "sub": "someone-else"}).encode())
    check("a changed payload is refused", refused(apple, {"idToken": f"{head}.{forged}.{sig}"}, "signature"))
    none_head = b64(json.dumps({"alg": "none", "kid": "k1"}).encode())
    check("alg none is refused", refused(apple, {"idToken": f"{none_head}.{body}."}, "RS256"))
    check("garbage is refused", refused(apple, {"idToken": "a.b.c"}, "JWT"))
    check("no token is refused", refused(apple, {}, "idToken"))

    g_claims = {**claims, "iss": "accounts.google.com", "aud": "123.apps.googleusercontent.com", "sub": "1098", "email_verified": True}
    check("a valid Google ID token gives its subject", google.verify({"idToken": jwt(key, "k1", g_claims)}).subject == "1098")
    check("an Apple token is not a Google token", refused(google, {"idToken": jwt(key, "k1", claims)}, "issuer"))
    unverified = google.verify({"idToken": jwt(key, "k1", {**g_claims, "email_verified": False})})
    check("an unverified email is not kept", unverified.display is None)


def main():
    test_id_tokens()
    print("\n" + (f"{len(FAILURES)} FAILED: {FAILURES}" if FAILURES else "ALL PASSED"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
