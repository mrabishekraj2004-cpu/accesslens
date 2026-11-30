from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi.testclient import TestClient

from accesslens.domain import RetrievedPassage
from accesslens.identity import ExternalIdentity, LoginRedirect, OIDCSettings
from accesslens.main import create_app
from accesslens.models import CitationResponse
from accesslens.workspaces import (
    WorkspaceDocument,
    WorkspaceIndexStatus,
    WorkspaceMember,
    WorkspaceMembership,
    WorkspacePrincipal,
)

WORKSPACE_ID = "8b88b3aa-fb85-42ee-8cb8-7807087cc831"
ADMIN_ID = "7e260222-d7f6-465e-a6c6-1e5b9a3ec111"
MEMBER_ID = "a6928821-8754-4487-a639-82648e6e9f00"


class FakeIdentityProvider:
    async def begin(self) -> LoginRedirect:
        return LoginRedirect("https://identity.example.test/authorize", "signed-flow")

    def verify_flow(self, cookie: str | None, state: str | None) -> str:
        if cookie != "signed-flow" or state != "trusted-state":
            raise ValueError("invalid flow")
        return "pkce-verifier"

    async def exchange_code(self, code: str, verifier: str) -> ExternalIdentity:
        assert code == "one-time-code" and verifier == "pkce-verifier"
        return ExternalIdentity(
            "https://identity.example.test", "provider-subject", "admin@example.test", "Admin"
        )


class FakeWorkspaceStore:
    def __init__(self) -> None:
        self.principals = {
            "admin-session": WorkspacePrincipal(ADMIN_ID, "admin@example.test", "Admin"),
            "member-session": WorkspacePrincipal(MEMBER_ID, "member@example.test", "Member"),
        }
        self.roles = {ADMIN_ID: "admin", MEMBER_ID: "member"}
        self.last_document_reader: tuple[str, str, date] | None = None
        self.draft_actor: str | None = None
        self.draft_id = "da2869ce-1df4-4e34-91f8-29c331940cc9"
        self.joined_as: tuple[str, str] | None = None

    async def resolve_session(self, token: str) -> WorkspacePrincipal | None:
        return self.principals.get(token)

    async def list_workspaces(self, user_id: str) -> list[WorkspaceMembership]:
        if user_id not in self.roles:
            return []
        return [
            WorkspaceMembership(
                WORKSPACE_ID, "northstar", "Northstar Robotics", self.roles[user_id]
            )
        ]

    async def join_workspace(self, user_id: str, code: str) -> str:
        self.joined_as = (user_id, code)
        return WORKSPACE_ID

    async def require_member(self, _workspace_id: str, user_id: str) -> str | None:
        return self.roles.get(user_id)

    async def list_documents(
        self, workspace_id: str, user_id: str, as_of: date
    ) -> list[WorkspaceDocument]:
        self.last_document_reader = (workspace_id, user_id, as_of)
        return []

    async def list_members(self, _workspace_id: str, _actor_id: str) -> list[WorkspaceMember]:
        return []

    async def index_status(
        self, _workspace_id: str, actor_id: str
    ) -> WorkspaceIndexStatus | None:
        if self.roles.get(actor_id) != "admin":
            return None
        now = datetime.now(UTC)
        return WorkspaceIndexStatus("ready", 2, 2, None, None, now, now)

    async def rebuild_index(self, _workspace_id: str, actor_id: str) -> WorkspaceIndexStatus:
        if self.roles.get(actor_id) != "admin":
            raise PermissionError("admin only")
        now = datetime.now(UTC)
        return WorkspaceIndexStatus("ready", 2, 2, None, now, now, now)

    async def create_draft(
        self,
        _workspace_id: str,
        actor_id: str,
        _policy_key: str,
        _version_label: str,
        _title: str,
        _body: str,
        _effective_start: date,
    ) -> tuple[str, str]:
        self.draft_actor = actor_id
        return "21eb6e0d-ff4c-43a9-a6cf-9ca887026821", self.draft_id

    async def complete_login(
        self,
        _issuer: str,
        _subject: str,
        _email: str,
        _display_name: str,
        session_token: str,
        _expires_at: datetime,
    ) -> WorkspacePrincipal:
        self.principals[session_token] = WorkspacePrincipal(ADMIN_ID, "admin@example.test", "Admin")
        return self.principals[session_token]

    async def revoke_session(self, session_token: str) -> None:
        self.principals.pop(session_token, None)

    async def search(
        self, _workspace_id: str, user_id: str, _question: str, as_of: date
    ) -> list[RetrievedPassage]:
        excerpt = (
            "For Northstar Robotics travel, the meal allowance is $55 per day."
            if user_id == MEMBER_ID
            else "For Northstar Robotics travel, the meal allowance is $80 per day."
        )
        citation = CitationResponse(
            citation_id=f"citation-{user_id}",
            version_id=f"version-{user_id}",
            passage_id=f"passage-{user_id}",
            start_offset=0,
            end_offset=len(excerpt),
            content_hash="a" * 64,
            query_date_mode="historical",
            as_of=as_of,
            title="Travel Policy",
            version_label="v1",
            effective_start=date(2026, 1, 1),
            effective_end=None,
            excerpt=excerpt,
        )
        return [RetrievedPassage(citation, 1, 0.0)]

    async def recheck_citations(
        self,
        _workspace_id: str,
        _user_id: str,
        _citations: list[CitationResponse],
        _as_of: date,
    ) -> bool:
        return True


class UnverifiedProvider:
    verified = False
    provider = "test-disabled"
    model_id = "none"
    prompt_revision = "none"


def client(
    store: FakeWorkspaceStore | None = None,
    provider: UnverifiedProvider | None = None,
) -> TestClient:
    enabled_oidc = OIDCSettings(
        issuer_url="https://identity.example.test",
        client_id="accesslens-test",
        client_secret="test-only",
        redirect_uri="https://app.example.test/api/v1/auth/callback",
        state_secret=b"test-state-secret-material-at-least-32-bytes",
        cookie_secure=False,
    )
    return TestClient(
        create_app(
            mode="fixtures",
            provider=provider,  # type: ignore[arg-type]
            workspace_repository=store or FakeWorkspaceStore(),
            identity_settings=enabled_oidc,
            identity_client=FakeIdentityProvider(),  # type: ignore[arg-type]
        )
    )


def test_workspace_identity_comes_from_session_not_demo_profile_header() -> None:
    store = FakeWorkspaceStore()
    http = client(store)
    denied = http.get(
        f"/api/v1/workspaces/{WORKSPACE_ID}/documents",
        headers={"X-Demo-Profile": "THEO"},
    )
    assert denied.status_code == 401

    http.cookies.set("accesslens_session", "member-session")
    selected = http.get(
        f"/api/v1/workspaces/{WORKSPACE_ID}/documents",
        headers={"X-Demo-Profile": "AMINA"},
        params={"as_of": "2026-10-31"},
    )
    assert selected.status_code == 200
    assert store.last_document_reader == (
        WORKSPACE_ID,
        MEMBER_ID,
        date(2026, 10, 31),
    )
    session = http.get("/api/v1/auth/session").json()
    assert session["authenticated"] is True
    assert session["user"]["user_id"] == MEMBER_ID
    assert session["workspaces"][0]["role"] == "member"


def test_member_cannot_use_admin_route_and_mutations_require_csrf() -> None:
    store = FakeWorkspaceStore()
    http = client(store)
    http.cookies.set("accesslens_session", "member-session")
    denied = http.get(f"/api/v1/workspaces/{WORKSPACE_ID}/members")
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "WORKSPACE_FORBIDDEN"
    index_status = http.get(f"/api/v1/workspaces/{WORKSPACE_ID}/index-status")
    assert index_status.status_code == 403
    rebuild = http.post(f"/api/v1/workspaces/{WORKSPACE_ID}/index/rebuild")
    assert rebuild.status_code == 403

    http.cookies.set("accesslens_session", "admin-session")
    body = {
        "policy_key": "travel",
        "version_label": "v2",
        "title": "Travel policy",
        "body": "The daily allowance is $80.",
        "effective_start": "2026-11-01",
    }
    no_csrf = http.post(f"/api/v1/workspaces/{WORKSPACE_ID}/documents/drafts", json=body)
    assert no_csrf.status_code == 403
    assert store.draft_actor is None

    csrf = http.get("/api/v1/auth/csrf").json()["csrf_token"]
    index_status = http.get(f"/api/v1/workspaces/{WORKSPACE_ID}/index-status")
    assert index_status.status_code == 200
    assert index_status.json()["state"] == "ready"
    rebuilt = http.post(
        f"/api/v1/workspaces/{WORKSPACE_ID}/index/rebuild",
        json={},
        headers={"X-CSRF-Token": csrf},
    )
    assert rebuilt.status_code == 200
    assert rebuilt.json()["active_generation"] == 2
    created = http.post(
        f"/api/v1/workspaces/{WORKSPACE_ID}/documents/drafts",
        json=body,
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 200
    assert created.json()["version_id"] == store.draft_id
    assert store.draft_actor == ADMIN_ID


def test_invite_join_uses_session_identity_and_does_not_accept_a_client_role() -> None:
    store = FakeWorkspaceStore()
    http = client(store)
    http.cookies.set("accesslens_session", "member-session")
    csrf = http.get("/api/v1/auth/csrf").json()["csrf_token"]
    joined = http.post(
        "/api/v1/workspaces/join",
        json={"invite_code": "one-use-invite-code-from-admin"},
        headers={"X-CSRF-Token": csrf},
    )
    assert joined.status_code == 200
    assert store.joined_as == (MEMBER_ID, "one-use-invite-code-from-admin")

    forged_role = http.post(
        "/api/v1/workspaces/join",
        json={"invite_code": "one-use-invite-code-from-admin", "role": "admin"},
        headers={"X-CSRF-Token": csrf},
    )
    assert forged_role.status_code == 400


def test_oidc_callback_creates_server_session_and_ignores_browser_profile_claims() -> None:
    store = FakeWorkspaceStore()
    http = client(store)
    login = http.get("/api/v1/auth/login", follow_redirects=False)
    assert login.status_code == 302
    assert "code_challenge_method=S256" not in login.headers["location"]
    assert "accesslens_oidc_flow" in login.headers["set-cookie"]

    callback = http.get(
        "/api/v1/auth/callback?code=one-time-code&state=trusted-state",
        headers={"X-Demo-Profile": "AMINA"},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"].endswith("/?workspaceAuth=signed-in")
    assert "HttpOnly" in callback.headers["set-cookie"]
    session = http.get("/api/v1/auth/session").json()
    assert session["authenticated"] is True
    assert session["user"]["user_id"] == ADMIN_ID
    assert session["user"]["email"] == "admin@example.test"


def test_sign_in_is_disabled_when_oidc_or_workspace_store_is_missing() -> None:
    http = TestClient(create_app(mode="fixtures"))
    response = http.get("/api/v1/auth/config")
    assert response.status_code == 200
    assert response.json() == {
        "identity_available": False,
        "identity_label": "Organization sign-in",
    }


def test_authenticated_question_returns_cited_excerpt_without_calling_a_model() -> None:
    http = client(provider=UnverifiedProvider())
    http.cookies.set("accesslens_session", "member-session")
    csrf = http.get("/api/v1/auth/csrf").json()["csrf_token"]
    answer = http.post(
        f"/api/v1/workspaces/{WORKSPACE_ID}/questions",
        json={"question": "What is the travel meal allowance?", "as_of": "2026-06-01"},
        headers={"X-CSRF-Token": csrf},
    )

    assert answer.status_code == 200
    payload = answer.json()
    assert payload["status"] == "answer"
    assert payload["mode"] == "retrieved_excerpt"
    assert "$55 per day" in payload["answer_text"]
    assert payload["claims"][0]["citation_ids"] == [payload["citations"][0]["citation_id"]]
    assert payload["provenance"]["provider"] is None
