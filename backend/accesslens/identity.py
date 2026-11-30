from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx


class IdentityProviderError(Exception):
    """Safe-to-handle identity provider failure; never includes provider response text."""


@dataclass(frozen=True)
class OIDCSettings:
    issuer_url: str
    client_id: str
    client_secret: str
    redirect_uri: str
    state_secret: bytes
    cookie_secure: bool = True

    @property
    def enabled(self) -> bool:
        return bool(
            self.issuer_url
            and self.client_id
            and self.client_secret
            and len(self.state_secret) >= 32
            and self.redirect_uri
        )

    @classmethod
    def from_env(cls) -> OIDCSettings:
        raw_secret = os.environ.get("ACCESSLENS_OIDC_STATE_SECRET", "")
        try:
            state_secret = base64.urlsafe_b64decode(raw_secret + "=" * (-len(raw_secret) % 4))
        except (ValueError, binascii.Error):
            state_secret = b""
        return cls(
            issuer_url=os.environ.get("ACCESSLENS_OIDC_ISSUER", "").rstrip("/"),
            client_id=os.environ.get("ACCESSLENS_OIDC_CLIENT_ID", ""),
            client_secret=os.environ.get("ACCESSLENS_OIDC_CLIENT_SECRET", ""),
            redirect_uri=os.environ.get("ACCESSLENS_OIDC_REDIRECT_URI", ""),
            state_secret=state_secret,
            cookie_secure=os.environ.get("ACCESSLENS_COOKIE_SECURE", "true").lower()
            not in {"0", "false", "no"},
        )


@dataclass(frozen=True)
class ExternalIdentity:
    issuer: str
    subject: str
    email: str
    display_name: str


@dataclass(frozen=True)
class LoginRedirect:
    url: str
    flow_cookie: str


class OIDCClient:
    """OIDC authorization-code client using verified UserInfo over TLS.

    Identity is keyed by the provider's stable subject, never by email. The ID
    token is deliberately not used as an identity source; claims come from the
    UserInfo endpoint reached with the access token returned by the configured
    issuer's authenticated token endpoint.
    """

    def __init__(
        self,
        settings: OIDCSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport
        self._metadata: dict[str, str] | None = None
        self._metadata_until = 0.0

    async def begin(self) -> LoginRedirect:
        if not self.settings.enabled:
            raise IdentityProviderError("identity provider is not configured")
        metadata = await self._discovery()
        state = _b64(secrets.token_bytes(32))
        verifier = _b64(secrets.token_bytes(48))
        challenge = _b64(hashlib.sha256(verifier.encode("ascii")).digest())
        payload = json.dumps(
            {"state": state, "verifier": verifier, "issued_at": int(time.time())},
            separators=(",", ":"),
        ).encode("utf-8")
        signed = (
            _b64(payload) + "." + _b64(hmac.digest(self.settings.state_secret, payload, "sha256"))
        )
        params = {
            "response_type": "code",
            "client_id": self.settings.client_id,
            "redirect_uri": self.settings.redirect_uri,
            "scope": "openid email profile",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return LoginRedirect(metadata["authorization_endpoint"] + "?" + urlencode(params), signed)

    def verify_flow(self, cookie_value: str | None, returned_state: str | None) -> str:
        if not cookie_value or not returned_state or "." not in cookie_value:
            raise IdentityProviderError("login state is missing")
        encoded_payload, encoded_signature = cookie_value.split(".", 1)
        try:
            payload = _unb64(encoded_payload)
            supplied_signature = _unb64(encoded_signature)
            expected_signature = hmac.digest(self.settings.state_secret, payload, "sha256")
            data: Any = json.loads(payload)
        except (ValueError, json.JSONDecodeError) as error:
            raise IdentityProviderError("login state is invalid") from error
        if not hmac.compare_digest(supplied_signature, expected_signature):
            raise IdentityProviderError("login state is invalid")
        issued_at = data.get("issued_at") if isinstance(data, dict) else None
        if (
            not isinstance(data, dict)
            or data.get("state") != returned_state
            or not isinstance(data.get("verifier"), str)
            or not isinstance(issued_at, int)
            or issued_at > int(time.time())
            or int(time.time()) - issued_at > 600
        ):
            raise IdentityProviderError("login state is invalid or expired")
        verifier = data["verifier"]
        if not isinstance(verifier, str):
            raise IdentityProviderError("login state is invalid")
        return verifier

    async def exchange_code(self, code: str, verifier: str) -> ExternalIdentity:
        if not self.settings.enabled or not code or len(code) > 2048:
            raise IdentityProviderError("authorization response is invalid")
        metadata = await self._discovery()
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(8.0), transport=self._transport, follow_redirects=False
        ) as client:
            try:
                token_response = await client.post(
                    metadata["token_endpoint"],
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": self.settings.redirect_uri,
                        "code_verifier": verifier,
                    },
                    auth=(self.settings.client_id, self.settings.client_secret),
                    headers={"Accept": "application/json"},
                )
                token_response.raise_for_status()
                token_payload = token_response.json()
                access_token = token_payload.get("access_token")
                if (
                    not isinstance(access_token, str)
                    or not access_token
                    or len(access_token) > 8192
                ):
                    raise IdentityProviderError("token response is invalid")
                userinfo_response = await client.get(
                    metadata["userinfo_endpoint"],
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/json",
                    },
                )
                userinfo_response.raise_for_status()
                claims = userinfo_response.json()
            except (httpx.HTTPError, ValueError) as error:
                raise IdentityProviderError("identity provider request failed") from error
        subject = claims.get("sub") if isinstance(claims, dict) else None
        email = claims.get("email") if isinstance(claims, dict) else None
        verified = claims.get("email_verified") if isinstance(claims, dict) else None
        name = claims.get("name") if isinstance(claims, dict) else None
        if (
            not isinstance(subject, str)
            or not subject
            or len(subject) > 500
            or not isinstance(email, str)
            or len(email) > 320
            or verified is not True
        ):
            raise IdentityProviderError("verified account claims are required")
        display_name = name.strip() if isinstance(name, str) else ""
        if not display_name:
            display_name = email.split("@", 1)[0]
        if len(display_name) > 160:
            display_name = display_name[:160]
        return ExternalIdentity(self.settings.issuer_url, subject, email, display_name)

    async def _discovery(self) -> dict[str, str]:
        if self._metadata is not None and self._metadata_until > time.monotonic():
            return self._metadata
        issuer = self.settings.issuer_url
        if not _secure_url(issuer) or not self.settings.enabled:
            raise IdentityProviderError("identity provider is not configured securely")
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(5.0), transport=self._transport, follow_redirects=False
        ) as client:
            try:
                response = await client.get(issuer + "/.well-known/openid-configuration")
                response.raise_for_status()
                raw = response.json()
            except (httpx.HTTPError, ValueError) as error:
                raise IdentityProviderError("identity provider discovery failed") from error
        if not isinstance(raw, dict) or raw.get("issuer", "").rstrip("/") != issuer:
            raise IdentityProviderError("identity provider issuer does not match configuration")
        endpoints: dict[str, str] = {}
        for key in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint"):
            value = raw.get(key)
            if not isinstance(value, str) or not _secure_url(value):
                raise IdentityProviderError("identity provider endpoint is invalid")
            endpoints[key] = value
        self._metadata = endpoints
        self._metadata_until = time.monotonic() + 600
        return endpoints


def _secure_url(value: str) -> bool:
    return value.startswith("https://") and len(value) < 2048


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
