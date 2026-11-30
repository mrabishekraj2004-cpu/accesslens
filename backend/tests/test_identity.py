from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from accesslens.identity import IdentityProviderError, OIDCClient, OIDCSettings


def settings() -> OIDCSettings:
    return OIDCSettings(
        issuer_url="https://identity.example.test",
        client_id="accesslens-test",
        client_secret="secret-for-test-only",
        redirect_uri="https://app.example.test/api/v1/auth/callback",
        state_secret=b"test-state-secret-material-at-least-32-bytes",
        cookie_secure=True,
    )


@pytest.mark.asyncio
async def test_oidc_flow_uses_pkce_and_verified_userinfo() -> None:
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": "https://identity.example.test",
                    "authorization_endpoint": "https://identity.example.test/authorize",
                    "token_endpoint": "https://identity.example.test/token",
                    "userinfo_endpoint": "https://identity.example.test/userinfo",
                },
            )
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "test-access-token"})
        if request.url.path == "/userinfo":
            assert request.headers["Authorization"] == "Bearer test-access-token"
            return httpx.Response(
                200,
                json={
                    "sub": "stable-provider-subject",
                    "email": "member@example.test",
                    "email_verified": True,
                    "name": "Test Member",
                },
            )
        return httpx.Response(404)

    client = OIDCClient(settings(), transport=httpx.MockTransport(handler))
    login = await client.begin()
    params = parse_qs(urlparse(login.url).query)
    assert params["code_challenge_method"] == ["S256"]
    verifier = client.verify_flow(login.flow_cookie, params["state"][0])
    identity = await client.exchange_code("one-time-code", verifier)

    assert identity.issuer == "https://identity.example.test"
    assert identity.subject == "stable-provider-subject"
    assert identity.email == "member@example.test"
    assert identity.display_name == "Test Member"
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_oidc_flow_rejects_tampered_state_unverified_email_and_insecure_endpoints() -> None:
    async def insecure_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": "https://identity.example.test",
                "authorization_endpoint": "https://identity.example.test/authorize",
                "token_endpoint": "https://identity.example.test/token",
                "userinfo_endpoint": "http://identity.example.test/userinfo",
            },
        )

    flow = OIDCClient(settings(), transport=httpx.MockTransport(insecure_handler))
    with pytest.raises(IdentityProviderError):
        await flow.begin()

    async def unverified_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": "https://identity.example.test",
                    "authorization_endpoint": "https://identity.example.test/authorize",
                    "token_endpoint": "https://identity.example.test/token",
                    "userinfo_endpoint": "https://identity.example.test/userinfo",
                },
            )
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "token"})
        return httpx.Response(
            200,
            json={
                "sub": "stable-subject",
                "email": "member@example.test",
                "email_verified": False,
            },
        )

    client = OIDCClient(settings(), transport=httpx.MockTransport(unverified_handler))
    login = await client.begin()
    params = parse_qs(urlparse(login.url).query)
    with pytest.raises(IdentityProviderError):
        client.verify_flow(login.flow_cookie + "tampered", params["state"][0])
    verifier = client.verify_flow(login.flow_cookie, params["state"][0])
    with pytest.raises(IdentityProviderError):
        await client.exchange_code("one-time-code", verifier)
