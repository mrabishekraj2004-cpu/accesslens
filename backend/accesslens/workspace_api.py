from __future__ import annotations

# FastAPI route dependencies use Depends() as intentional parameter defaults.
# ruff: noqa: B008
import asyncio
import logging
import os
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse

from .domain import ModelProvider, RequestRateLimiter, RetrievedPassage
from .errors import AccessLensError
from .identity import IdentityProviderError, OIDCClient, OIDCSettings
from .models import AnswerClaim, AnswerProvenance, CitationResponse
from .rate_limit import RateLimiterUnavailable
from .services import (
    GENERATION_TIMEOUT_SECONDS,
    MAX_EVIDENCE_CONTEXT_TOKENS,
    MAX_MODEL_OUTPUT_BYTES,
    MAX_MODEL_OUTPUT_TOKENS,
    SYSTEM_INSTRUCTION,
    ProviderRefusal,
    build_untrusted_evidence_payload,
    validate_model_result,
    validate_question,
)
from .workspace_models import (
    AddGrantRequest,
    AuditEventResponse,
    AuditListResponse,
    AuthSessionResponse,
    AuthUserResponse,
    DraftPolicyRequest,
    DraftPolicyResponse,
    GrantListResponse,
    GrantResponse,
    IdentityConfigResponse,
    InviteRequest,
    InviteResponse,
    JoinWorkspaceRequest,
    MemberListResponse,
    MemberResponse,
    PublishPolicyRequest,
    PublishPolicyResponse,
    RevokeGrantResponse,
    WorkspaceAnswerResponse,
    WorkspaceCitationPreviewRequest,
    WorkspaceCitationPreviewResponse,
    WorkspaceDocumentListResponse,
    WorkspaceDocumentResponse,
    WorkspaceDocumentViewResponse,
    WorkspaceIndexStatusResponse,
    WorkspaceMembershipResponse,
    WorkspaceQuestionRequest,
)
from .workspaces import (
    WorkspaceAuditEvent,
    WorkspaceDocument,
    WorkspaceDocumentView,
    WorkspaceGrant,
    WorkspaceIndexStatus,
    WorkspaceMember,
    WorkspaceMembership,
    WorkspacePrincipal,
)

SESSION_COOKIE = "accesslens_session"
CSRF_COOKIE = "accesslens_csrf"
FLOW_COOKIE = "accesslens_oidc_flow"
SESSION_TTL_SECONDS = 12 * 60 * 60


class WorkspaceStore(Protocol):
    async def complete_login(
        self,
        issuer: str,
        subject: str,
        email: str,
        display_name: str,
        session_token: str,
        expires_at: datetime,
    ) -> WorkspacePrincipal: ...
    async def resolve_session(self, session_token: str) -> WorkspacePrincipal | None: ...
    async def revoke_session(self, session_token: str) -> None: ...
    async def list_workspaces(self, user_id: str) -> list[WorkspaceMembership]: ...
    async def join_workspace(self, user_id: str, code: str) -> str: ...
    async def require_member(self, workspace_id: str, user_id: str) -> str | None: ...
    async def create_invite(
        self,
        workspace_id: str,
        actor_id: str,
        code: str,
        role: str,
        expires_at: datetime,
        max_uses: int,
    ) -> str: ...
    async def list_members(self, workspace_id: str, actor_id: str) -> list[WorkspaceMember]: ...
    async def list_documents(
        self, workspace_id: str, user_id: str, as_of: date
    ) -> list[WorkspaceDocument]: ...
    async def view_document(
        self, workspace_id: str, user_id: str, version_id: str, as_of: date
    ) -> WorkspaceDocumentView | None: ...
    async def create_draft(
        self,
        workspace_id: str,
        actor_id: str,
        policy_key: str,
        version_label: str,
        title: str,
        body: str,
        effective_start: date,
    ) -> tuple[str, str]: ...
    async def publish(
        self, workspace_id: str, actor_id: str, version_id: str, user_ids: list[str]
    ) -> int: ...
    async def list_grants(self, workspace_id: str, actor_id: str) -> list[WorkspaceGrant]: ...
    async def add_grant(
        self, workspace_id: str, actor_id: str, version_id: str, user_id: str
    ) -> str: ...
    async def revoke_grant(self, workspace_id: str, actor_id: str, grant_id: str) -> bool: ...
    async def audit(self, workspace_id: str, actor_id: str) -> list[WorkspaceAuditEvent]: ...
    async def index_status(
        self, workspace_id: str, actor_id: str
    ) -> WorkspaceIndexStatus | None: ...
    async def rebuild_index(
        self, workspace_id: str, actor_id: str
    ) -> WorkspaceIndexStatus: ...
    async def search(
        self, workspace_id: str, user_id: str, question: str, as_of: date
    ) -> list[RetrievedPassage]: ...
    async def recheck_citations(
        self,
        workspace_id: str,
        user_id: str,
        citations: list[CitationResponse],
        as_of: date,
    ) -> bool: ...
    async def preview(
        self,
        workspace_id: str,
        user_id: str,
        version_id: str,
        passage_id: str,
        content_hash: str,
        as_of: date,
    ) -> CitationResponse | None: ...


def create_workspace_router(
    repository: WorkspaceStore | None,
    oidc: OIDCClient,
    oidc_settings: OIDCSettings,
    provider: ModelProvider | None,
    limiter: RequestRateLimiter,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    async def principal(request: Request) -> WorkspacePrincipal:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        raw_session = request.cookies.get(SESSION_COOKIE)
        if not raw_session:
            raise AccessLensError("UNAUTHENTICATED")
        try:
            session = await repository.resolve_session(raw_session)
        except Exception as error:
            raise AccessLensError("WORKSPACE_UNAVAILABLE") from error
        if session is None:
            raise AccessLensError("UNAUTHENTICATED")
        return session

    async def membership(
        workspace_id: UUID, actor: WorkspacePrincipal = Depends(principal)
    ) -> WorkspacePrincipal:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        try:
            role = await repository.require_member(str(workspace_id), actor.user_id)
        except Exception as error:
            raise AccessLensError("WORKSPACE_UNAVAILABLE") from error
        if role not in {"admin", "member"}:
            raise AccessLensError("WORKSPACE_UNAVAILABLE")
        return actor

    async def admin(
        workspace_id: UUID, actor: WorkspacePrincipal = Depends(membership)
    ) -> WorkspacePrincipal:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        role = await repository.require_member(str(workspace_id), actor.user_id)
        if role != "admin":
            raise AccessLensError("WORKSPACE_FORBIDDEN")
        return actor

    def require_csrf(request: Request) -> None:
        cookie = request.cookies.get(CSRF_COOKIE, "")
        supplied = request.headers.get("X-CSRF-Token", "")
        if len(cookie) < 32 or not secrets.compare_digest(cookie, supplied):
            raise AccessLensError("WORKSPACE_FORBIDDEN")

    @router.get("/auth/config", response_model=IdentityConfigResponse)
    async def identity_config() -> IdentityConfigResponse:
        return IdentityConfigResponse(
            identity_available=oidc_settings.enabled and repository is not None,
            identity_label="Organization sign-in",
        )

    @router.get("/auth/csrf")
    async def csrf_token(request: Request, response: Response) -> dict[str, str]:
        token = request.cookies.get(CSRF_COOKIE, "")
        if len(token) < 32:
            token = secrets.token_urlsafe(32)
            response.set_cookie(
                CSRF_COOKIE,
                token,
                max_age=SESSION_TTL_SECONDS,
                httponly=False,
                secure=oidc_settings.cookie_secure,
                samesite="lax",
                path="/",
            )
        return {"csrf_token": token}

    @router.get("/auth/login")
    async def begin_login() -> Response:
        if repository is None or not oidc_settings.enabled:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        try:
            login = await oidc.begin()
        except IdentityProviderError as error:
            logging.getLogger("accesslens.auth").warning("identity_discovery_unavailable")
            raise AccessLensError("AUTH_NOT_CONFIGURED") from error
        response = RedirectResponse(login.url, status_code=302)
        response.set_cookie(
            FLOW_COOKIE,
            login.flow_cookie,
            max_age=600,
            httponly=True,
            secure=oidc_settings.cookie_secure,
            samesite="lax",
            path="/api/v1/auth/callback",
        )
        return response

    @router.get("/auth/callback")
    async def finish_login(
        request: Request,
        code: str | None = Query(default=None, max_length=2048),
        state: str | None = Query(default=None, max_length=512),
        error: str | None = Query(default=None, max_length=128),
    ) -> Response:
        if repository is None or not oidc_settings.enabled:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        if error is not None:
            redirect = _frontend_redirect("sign-in")
            failed = RedirectResponse(redirect, status_code=303)
            _clear_flow_cookie(failed, oidc_settings.cookie_secure)
            return failed
        try:
            verifier = oidc.verify_flow(request.cookies.get(FLOW_COOKIE), state)
            if code is None:
                raise IdentityProviderError("authorization code is missing")
            identity = await oidc.exchange_code(code, verifier)
            session_token = secrets.token_urlsafe(32)
            expires_at = datetime.now(UTC) + timedelta(seconds=SESSION_TTL_SECONDS)
            await repository.complete_login(
                identity.issuer,
                identity.subject,
                identity.email,
                identity.display_name,
                session_token,
                expires_at,
            )
        except IdentityProviderError as error:
            logging.getLogger("accesslens.auth").warning("identity_callback_rejected")
            raise AccessLensError("UNAUTHENTICATED") from error
        except Exception as error:
            logging.getLogger("accesslens.auth").error("identity_session_create_failed")
            raise AccessLensError("WORKSPACE_UNAVAILABLE") from error
        result = RedirectResponse(_frontend_redirect("signed-in"), status_code=303)
        result.set_cookie(
            SESSION_COOKIE,
            session_token,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            secure=oidc_settings.cookie_secure,
            samesite="lax",
            path="/api/v1",
        )
        result.set_cookie(
            CSRF_COOKIE,
            secrets.token_urlsafe(32),
            max_age=SESSION_TTL_SECONDS,
            httponly=False,
            secure=oidc_settings.cookie_secure,
            samesite="lax",
            path="/",
        )
        _clear_flow_cookie(result, oidc_settings.cookie_secure)
        return result

    @router.get("/auth/session", response_model=AuthSessionResponse)
    async def current_session(
        request: Request,
    ) -> AuthSessionResponse:
        if repository is None or not oidc_settings.enabled:
            return AuthSessionResponse(authenticated=False)
        raw_session = request.cookies.get(SESSION_COOKIE)
        if not raw_session:
            return AuthSessionResponse(authenticated=False)
        try:
            session = await repository.resolve_session(raw_session)
            if session is None:
                return AuthSessionResponse(authenticated=False)
            workspaces = await repository.list_workspaces(session.user_id)
        except Exception as error:
            raise AccessLensError("WORKSPACE_UNAVAILABLE") from error
        return AuthSessionResponse(
            authenticated=True,
            user=AuthUserResponse(
                user_id=UUID(session.user_id),
                email=session.email,
                display_name=session.display_name,
            ),
            workspaces=[
                WorkspaceMembershipResponse.model_validate(item.__dict__) for item in workspaces
            ],
        )

    @router.post("/auth/logout")
    async def logout(
        request: Request,
        actor: WorkspacePrincipal = Depends(principal),
    ) -> Response:
        require_csrf(request)
        if repository is not None:
            raw_session = request.cookies.get(SESSION_COOKIE)
            if raw_session:
                await repository.revoke_session(raw_session)
        result = Response(status_code=204)
        result.delete_cookie(
            SESSION_COOKIE,
            path="/api/v1",
            secure=oidc_settings.cookie_secure,
            httponly=True,
            samesite="lax",
        )
        result.delete_cookie(
            CSRF_COOKIE,
            path="/",
            secure=oidc_settings.cookie_secure,
            httponly=False,
            samesite="lax",
        )
        return result

    @router.post("/workspaces/join")
    async def join_workspace(
        body: JoinWorkspaceRequest,
        request: Request,
        actor: WorkspacePrincipal = Depends(principal),
    ) -> dict[str, str]:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        try:
            workspace_id = await repository.join_workspace(actor.user_id, body.invite_code)
        except Exception as error:
            raise AccessLensError("INVITE_UNAVAILABLE") from error
        return {"workspace_id": workspace_id, "message": "You joined the workspace."}

    @router.post("/workspaces/{workspace_id}/invites", response_model=InviteResponse)
    async def create_invite(
        workspace_id: UUID,
        body: InviteRequest,
        request: Request,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> InviteResponse:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        code = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + timedelta(days=body.expires_in_days)
        try:
            invite_id = await repository.create_invite(
                str(workspace_id), actor.user_id, code, body.role, expires_at, body.max_uses
            )
        except Exception as error:
            raise AccessLensError("WORKSPACE_INPUT_INVALID") from error
        return InviteResponse(
            invite_id=UUID(invite_id),
            invite_code=code,
            role=body.role,
            expires_at=expires_at,
            max_uses=body.max_uses,
            warning="Copy this invite code now. It is shown only once.",
        )

    @router.get("/workspaces/{workspace_id}/members", response_model=MemberListResponse)
    async def list_members(
        workspace_id: UUID,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> MemberListResponse:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        members = await repository.list_members(str(workspace_id), actor.user_id)
        return MemberListResponse(
            members=[MemberResponse.model_validate(item.__dict__) for item in members]
        )

    @router.get(
        "/workspaces/{workspace_id}/documents", response_model=WorkspaceDocumentListResponse
    )
    async def list_documents(
        workspace_id: UUID,
        actor: WorkspacePrincipal = Depends(membership),
        as_of: Annotated[date | None, Query()] = None,
    ) -> WorkspaceDocumentListResponse:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        requested = as_of or date.today()
        try:
            documents = await repository.list_documents(str(workspace_id), actor.user_id, requested)
        except Exception as error:
            raise AccessLensError("WORKSPACE_UNAVAILABLE") from error
        return WorkspaceDocumentListResponse(
            documents=[
                WorkspaceDocumentResponse.model_validate(item.__dict__) for item in documents
            ],
            as_of=requested,
            scope_notice=(
                "Historical dates select effective versions; current grants are checked "
                "on every read."
            ),
        )

    @router.get(
        "/workspaces/{workspace_id}/documents/{version_id}/view",
        response_model=WorkspaceDocumentViewResponse,
    )
    async def view_workspace_document(
        workspace_id: UUID,
        version_id: UUID,
        actor: WorkspacePrincipal = Depends(membership),
        as_of: Annotated[date | None, Query()] = None,
    ) -> WorkspaceDocumentViewResponse:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        requested = as_of or date.today()
        if requested < date(1900, 1, 1) or requested > date(2100, 12, 31):
            raise AccessLensError("WORKSPACE_INPUT_INVALID")
        try:
            view = await repository.view_document(
                str(workspace_id), actor.user_id, str(version_id), requested
            )
        except Exception as error:
            raise AccessLensError("WORKSPACE_UNAVAILABLE") from error
        if view is None:
            raise AccessLensError("SOURCE_UNAVAILABLE")
        return WorkspaceDocumentViewResponse(**view.__dict__)

    @router.post("/workspaces/{workspace_id}/documents/drafts", response_model=DraftPolicyResponse)
    async def create_draft(
        workspace_id: UUID,
        body: DraftPolicyRequest,
        request: Request,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> DraftPolicyResponse:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        try:
            document_id, version_id = await repository.create_draft(
                str(workspace_id),
                actor.user_id,
                body.policy_key,
                body.version_label,
                body.title,
                body.body,
                body.effective_start,
            )
        except ValueError as error:
            raise AccessLensError("WORKSPACE_INPUT_INVALID") from error
        except Exception as error:
            raise AccessLensError("WORKSPACE_INPUT_INVALID") from error
        return DraftPolicyResponse(
            document_id=UUID(document_id),
            version_id=UUID(version_id),
            status="draft",
            message="Draft saved. Publishing is a separate admin action.",
        )

    @router.post(
        "/workspaces/{workspace_id}/documents/publish", response_model=PublishPolicyResponse
    )
    async def publish_policy(
        workspace_id: UUID,
        body: PublishPolicyRequest,
        request: Request,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> PublishPolicyResponse:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        try:
            count = await repository.publish(
                str(workspace_id),
                actor.user_id,
                str(body.version_id),
                [str(user_id) for user_id in body.grant_to_user_ids],
            )
        except Exception as error:
            raise AccessLensError("WORKSPACE_INPUT_INVALID") from error
        return PublishPolicyResponse(
            version_id=body.version_id,
            status="published",
            grant_count=count,
            message="Policy published. Each selected member can read it immediately.",
        )

    @router.get("/workspaces/{workspace_id}/grants", response_model=GrantListResponse)
    async def list_grants(
        workspace_id: UUID,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> GrantListResponse:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        grants = await repository.list_grants(str(workspace_id), actor.user_id)
        return GrantListResponse(
            grants=[GrantResponse.model_validate(item.__dict__) for item in grants]
        )

    @router.post("/workspaces/{workspace_id}/grants", response_model=GrantResponse)
    async def add_grant(
        workspace_id: UUID,
        body: AddGrantRequest,
        request: Request,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> GrantResponse:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        try:
            await repository.add_grant(
                str(workspace_id), actor.user_id, str(body.version_id), str(body.user_id)
            )
        except Exception as error:
            raise AccessLensError("WORKSPACE_INPUT_INVALID") from error
        grants = await repository.list_grants(str(workspace_id), actor.user_id)
        matching = next(
            (
                grant
                for grant in grants
                if grant.version_id == str(body.version_id)
                and grant.user_id == str(body.user_id)
                and grant.revoked_at is None
            ),
            None,
        )
        if matching is None:
            raise AccessLensError("WORKSPACE_UNAVAILABLE")
        return GrantResponse.model_validate(matching.__dict__)

    @router.delete(
        "/workspaces/{workspace_id}/grants/{grant_id}", response_model=RevokeGrantResponse
    )
    async def revoke_grant(
        workspace_id: UUID,
        grant_id: UUID,
        request: Request,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> RevokeGrantResponse:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        revoked = await repository.revoke_grant(str(workspace_id), actor.user_id, str(grant_id))
        return RevokeGrantResponse(
            revoked=revoked,
            message=(
                "Access was revoked. New requests and old citations now require "
                "fresh authorization."
            )
            if revoked
            else "This grant is already revoked or unavailable.",
        )

    @router.get("/workspaces/{workspace_id}/audit", response_model=AuditListResponse)
    async def list_audit(
        workspace_id: UUID,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> AuditListResponse:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        events = await repository.audit(str(workspace_id), actor.user_id)
        return AuditListResponse(
            events=[AuditEventResponse.model_validate(item.__dict__) for item in events]
        )

    @router.get(
        "/workspaces/{workspace_id}/index-status",
        response_model=WorkspaceIndexStatusResponse,
    )
    async def workspace_index_status(
        workspace_id: UUID,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> WorkspaceIndexStatusResponse:
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        status = await repository.index_status(str(workspace_id), actor.user_id)
        if status is None:
            raise AccessLensError("WORKSPACE_UNAVAILABLE")
        return WorkspaceIndexStatusResponse.model_validate(status.__dict__)

    @router.post(
        "/workspaces/{workspace_id}/index/rebuild",
        response_model=WorkspaceIndexStatusResponse,
    )
    async def rebuild_workspace_index(
        workspace_id: UUID,
        request: Request,
        actor: WorkspacePrincipal = Depends(admin),
    ) -> WorkspaceIndexStatusResponse:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        try:
            status = await repository.rebuild_index(str(workspace_id), actor.user_id)
        except Exception as error:
            logging.getLogger("accesslens.workspace").error(
                "workspace_index_rebuild_failed exception_type=%s", type(error).__name__
            )
            raise AccessLensError("RETRIEVAL_UNAVAILABLE") from error
        return WorkspaceIndexStatusResponse.model_validate(status.__dict__)

    @router.post("/workspaces/{workspace_id}/questions", response_model=WorkspaceAnswerResponse)
    async def ask_workspace(
        workspace_id: UUID,
        body: WorkspaceQuestionRequest,
        request: Request,
        actor: WorkspacePrincipal = Depends(membership),
    ) -> WorkspaceAnswerResponse:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        source_ip = request.client.host if request.client is not None else "unknown"
        try:
            retry_after = await limiter.check_question(source_ip)
        except RateLimiterUnavailable as error:
            raise AccessLensError("RETRIEVAL_UNAVAILABLE") from error
        if retry_after is not None:
            raise AccessLensError("RATE_LIMITED", retry_after=retry_after)
        question = validate_question(body.question)
        as_of = body.as_of or date.today()
        if as_of < date(1900, 1, 1) or as_of > date(2100, 12, 31):
            raise AccessLensError("WORKSPACE_INPUT_INVALID")
        try:
            passages = await repository.search(str(workspace_id), actor.user_id, question, as_of)
        except AccessLensError:
            raise
        except Exception as error:
            logging.getLogger("accesslens.workspace").error(
                "workspace_question_search_failed exception_type=%s", type(error).__name__
            )
            raise AccessLensError("RETRIEVAL_UNAVAILABLE") from error
        request_id = getattr(request.state, "request_id", "unavailable")
        generation = "workspace:" + str(workspace_id)
        if not passages:
            return WorkspaceAnswerResponse(
                request_id=request_id,
                status="insufficient_evidence",
                mode="retrieval_only",
                as_of=as_of,
                corpus_generation=generation,
                answer_text=(
                    "I can’t answer that from the documents you can access in this workspace."
                ),
                claims=[],
                citations=[],
                provenance=AnswerProvenance(),
            )
        allowed = passages[:5]
        try:
            context_still_authorized = await repository.recheck_citations(
                str(workspace_id), actor.user_id, [item.citation for item in allowed], as_of
            )
        except Exception as error:
            logging.getLogger("accesslens.workspace").error(
                "workspace_question_context_recheck_failed exception_type=%s",
                type(error).__name__,
            )
            raise AccessLensError("RETRIEVAL_UNAVAILABLE") from error
        if not context_still_authorized:
            raise AccessLensError("ACCESS_STATE_CHANGED")

        # Keep the authenticated workspace useful without a provider key. This
        # path returns one already-authorized source passage verbatim; it does
        # not paraphrase or claim a model-generated answer. The citation is
        # rechecked again below before it leaves the API.
        if provider is None or not provider.verified:
            citation = allowed[0].citation
            excerpt = citation.excerpt.strip()
            quoted_excerpt = excerpt[:440] + ("…" if len(excerpt) > 440 else "")
            answer_text = f'The accessible source says: “{quoted_excerpt}”'
            try:
                still_authorized = await repository.recheck_citations(
                    str(workspace_id), actor.user_id, [citation], as_of
                )
            except Exception as error:
                logging.getLogger("accesslens.workspace").error(
                    "workspace_question_final_recheck_failed exception_type=%s",
                    type(error).__name__,
                )
                raise AccessLensError("RETRIEVAL_UNAVAILABLE") from error
            if not still_authorized:
                raise AccessLensError("ACCESS_STATE_CHANGED")
            return WorkspaceAnswerResponse(
                request_id=request_id,
                status="answer",
                mode="retrieved_excerpt",
                as_of=as_of,
                corpus_generation=generation,
                answer_text=answer_text,
                claims=[AnswerClaim(text=answer_text, citation_ids=[citation.citation_id])],
                citations=[citation],
                provenance=AnswerProvenance(),
            )

        payload = build_untrusted_evidence_payload(question, allowed)
        try:
            token_count = provider.count_input_tokens(SYSTEM_INSTRUCTION, payload)
            if not isinstance(token_count, int) or isinstance(token_count, bool) or token_count < 0:
                raise ValueError("token count unavailable")
            if token_count > MAX_EVIDENCE_CONTEXT_TOKENS:
                raise ValueError("authorized context exceeds token budget")
            async with asyncio.timeout(GENERATION_TIMEOUT_SECONDS):
                generated = await provider.generate(
                    SYSTEM_INSTRUCTION, payload, max_output_tokens=MAX_MODEL_OUTPUT_TOKENS
                )
        except ProviderRefusal as error:
            raise AccessLensError("MODEL_OUTPUT_REJECTED") from error
        except TimeoutError as error:
            raise AccessLensError("MODEL_TIMEOUT") from error
        except Exception as error:
            raise AccessLensError("LIVE_MODEL_UNAVAILABLE") from error
        if len(generated.output_json.encode("utf-8")) > MAX_MODEL_OUTPUT_BYTES:
            raise AccessLensError("MODEL_OUTPUT_REJECTED")
        evidence_ids = {item.citation.citation_id for item in allowed}
        output = validate_model_result(generated.output_json, evidence_ids)
        selected_ids = set(output.citation_ids)
        citations = [item.citation for item in allowed if item.citation.citation_id in selected_ids]
        if output.status == "insufficient_evidence":
            answer_text = "I can’t answer that from the documents you can access in this workspace."
            claims: list[AnswerClaim] = []
            citations = []
        elif output.status == "conflict":
            answer_text = (
                "The accessible policies conflict. Review the cited versions before deciding."
            )
            claims = []
        else:
            claims = [
                AnswerClaim(text=claim.text, citation_ids=claim.citation_ids)
                for claim in output.claims
            ]
            answer_text = " ".join(claim.text for claim in claims)
        try:
            valid = await repository.recheck_citations(
                str(workspace_id), actor.user_id, list(citations), as_of
            )
        except Exception as error:
            logging.getLogger("accesslens.workspace").error(
                "workspace_question_model_recheck_failed exception_type=%s",
                type(error).__name__,
            )
            raise AccessLensError("RETRIEVAL_UNAVAILABLE") from error
        if not valid:
            raise AccessLensError("ACCESS_STATE_CHANGED")
        usage = generated.usage
        return WorkspaceAnswerResponse(
            request_id=request_id,
            status=output.status,
            mode="live_model",
            as_of=as_of,
            corpus_generation=generation,
            answer_text=answer_text,
            claims=claims,
            citations=citations,
            provenance=AnswerProvenance(
                provider=usage.provider,
                model_id=usage.model_id,
                prompt_revision=provider.prompt_revision,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
            ),
        )

    @router.post(
        "/workspaces/{workspace_id}/citations/preview",
        response_model=WorkspaceCitationPreviewResponse,
    )
    async def preview_workspace_citation(
        workspace_id: UUID,
        body: WorkspaceCitationPreviewRequest,
        request: Request,
        actor: WorkspacePrincipal = Depends(membership),
    ) -> WorkspaceCitationPreviewResponse:
        require_csrf(request)
        if repository is None:
            raise AccessLensError("AUTH_NOT_CONFIGURED")
        try:
            citation = await repository.preview(
                str(workspace_id),
                actor.user_id,
                str(body.version_id),
                str(body.passage_id),
                body.content_hash,
                body.as_of,
            )
        except Exception as error:
            raise AccessLensError("WORKSPACE_UNAVAILABLE") from error
        if citation is None or citation.citation_id != body.citation_id:
            raise AccessLensError("SOURCE_UNAVAILABLE")
        return WorkspaceCitationPreviewResponse(
            citation=citation.model_dump(mode="json"), access_checked_at=datetime.now(UTC)
        )

    return router


def _clear_flow_cookie(response: Response, secure: bool) -> None:
    response.delete_cookie(
        FLOW_COOKIE, path="/api/v1/auth/callback", secure=secure, httponly=True, samesite="lax"
    )


def _frontend_redirect(result: str) -> str:
    base = os.environ.get("ACCESSLENS_FRONTEND_ORIGIN", "http://127.0.0.1:5173").rstrip("/")
    return f"{base}/?workspaceAuth={result}"
