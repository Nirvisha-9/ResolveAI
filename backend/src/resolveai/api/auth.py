"""Demo logins and signed session tokens.

A token carries a username and an expiry time. The tenant is looked up from
configuration on every request and is never read from the request itself. This
is a demonstration: everyone shares one password, and there is no rate limit.
"""

import base64
import binascii
import hashlib
import hmac
import json
import time
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from resolveai import settings
from resolveai.tenants import load_tenant

SESSION_SECONDS = 8 * 3600
MIN_SECRET_LENGTH = 32


class User(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    username: str
    display_name: str
    tenant_id: str
    role: Literal["analyst", "reviewer"]  # only a reviewer may approve or reject


class Sessions:
    def __init__(self, secret: str, password: str, users: list[User]):
        if len(secret) < MIN_SECRET_LENGTH:
            raise ValueError(f"SESSION_SECRET must have at least {MIN_SECRET_LENGTH} characters")
        self._secret = secret.encode()
        self._password = password.encode()
        self._users = {u.username: u for u in users}

    @classmethod
    def from_environment(cls) -> "Sessions":
        raw = yaml.safe_load((settings.tenants_dir() / "demo_users.yaml").read_text())
        users = [User.model_validate(u) for u in raw["users"]]
        for user in users:
            load_tenant(user.tenant_id)  # a typo fails at startup, not at login
        return cls(settings.require_env("SESSION_SECRET"), settings.require_env("DEMO_LOGIN_PASSWORD"), users)

    def login(self, username: str, password: str) -> tuple[str, User] | None:
        correct = hmac.compare_digest(password.encode(), self._password)  # constant time
        user = self._users.get(username)
        if not correct or user is None:
            return None
        return self.issue(username, int(time.time()) + SESSION_SECONDS), user

    def issue(self, username: str, expires: int) -> str:
        payload = json.dumps({"sub": username, "exp": expires}).encode()
        return f"{_encode(payload)}.{_encode(self._sign(payload))}"

    def user_for(self, token: str) -> User | None:
        try:
            payload, signature = (_decode(part) for part in token.split("."))
        except (ValueError, binascii.Error):
            return None
        # Check the signature before reading anything inside the payload.
        if not hmac.compare_digest(signature, self._sign(payload)):
            return None
        claims = json.loads(payload)
        return self._users.get(claims["sub"]) if claims["exp"] > time.time() else None

    def _sign(self, payload: bytes) -> bytes:
        return hmac.new(self._secret, payload, hashlib.sha256).digest()


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


def _decode(part: str) -> bytes:
    return base64.b64decode(part.encode(), altchars=b"-_", validate=True)
