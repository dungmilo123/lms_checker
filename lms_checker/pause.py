"""Remembers which credentials CAS rejected, so they are not submitted again.

Only a random salt and a slow scrypt digest are saved, never the password.
"""

import hashlib
import hmac
import json
import secrets


def _digest(credentials, salt):
    # JSON keeps ("ab", "c") and ("a", "bc") apart.
    data = json.dumps(credentials).encode()
    return hashlib.scrypt(data, salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=2**26).hex()


def remember(credentials):
    salt = secrets.token_hex(16)
    return {"salt": salt, "digest": _digest(credentials, salt)}


def is_same(rejected, credentials):
    return hmac.compare_digest(rejected["digest"], _digest(credentials, rejected["salt"]))
