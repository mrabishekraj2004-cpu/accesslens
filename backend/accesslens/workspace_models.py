from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .models import AnswerResponse


class StrictWorkspaceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IdentityConfigResponse(StrictWorkspaceModel):
    identity_available: bool
    identity_label: str


class WorkspaceMembershipResponse(StrictWorkspaceModel):
    workspace_id: UUID
    slug: str
    name: str
    role: Literal["admin", "member"]


class AuthUserResponse(StrictWorkspaceModel):
    user_id: UUID
    email: str
    display_name: str


class AuthSessionResponse(StrictWorkspaceModel):
    authenticated: bool
    user: AuthUserResponse | None = None
    workspaces: list[WorkspaceMembershipResponse] = Field(default_factory=list)


class JoinWorkspaceRequest(StrictWorkspaceModel):
    invite_code: Annotated[str, StringConstraints(min_length=20, max_length=200)]


class InviteRequest(StrictWorkspaceModel):
    role: Literal["admin", "member"] = "member"
    expires_in_days: int = Field(default=7, ge=1, le=30)
    max_uses: int = Field(default=1, ge=1, le=100)


class InviteResponse(StrictWorkspaceModel):
    invite_id: UUID
    invite_code: str
    role: Literal["admin", "member"]
    expires_at: datetime
    max_uses: int
    warning: str


class WorkspaceDocumentResponse(StrictWorkspaceModel):
    document_id: UUID
    policy_key: str
    title: str
    version_id: UUID
    version_label: str
    status: Literal["draft", "published", "deleted"]
    effective_start: date
    effective_end: date | None
    created_by: UUID
    created_at: datetime
    published_by: UUID | None
    published_at: datetime | None


class WorkspaceDocumentListResponse(StrictWorkspaceModel):
    documents: list[WorkspaceDocumentResponse]
    as_of: date
    scope_notice: str


class WorkspaceDocumentViewResponse(StrictWorkspaceModel):
    document_id: UUID
    version_id: UUID
    title: str
    version_label: str
    effective_start: date
    effective_end: date | None
    as_of: date
    historical: bool
    content: str


class DraftPolicyRequest(StrictWorkspaceModel):
    policy_key: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    version_label: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    title: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    body: Annotated[str, StringConstraints(min_length=1, max_length=100000)]
    effective_start: date


class DraftPolicyResponse(StrictWorkspaceModel):
    document_id: UUID
    version_id: UUID
    status: Literal["draft"]
    message: str


class PublishPolicyRequest(StrictWorkspaceModel):
    version_id: UUID
    grant_to_user_ids: list[UUID] = Field(min_length=1, max_length=100)


class PublishPolicyResponse(StrictWorkspaceModel):
    version_id: UUID
    status: Literal["published"]
    grant_count: int
    message: str


class MemberResponse(StrictWorkspaceModel):
    user_id: UUID
    email: str
    display_name: str
    role: Literal["admin", "member"]
    joined_at: datetime


class MemberListResponse(StrictWorkspaceModel):
    members: list[MemberResponse]


class GrantResponse(StrictWorkspaceModel):
    grant_id: UUID
    version_id: UUID
    user_id: UUID
    email: str
    version_label: str
    title: str
    created_by: str
    created_at: datetime
    revoked_by: str | None
    revoked_at: datetime | None


class GrantListResponse(StrictWorkspaceModel):
    grants: list[GrantResponse]


class AddGrantRequest(StrictWorkspaceModel):
    version_id: UUID
    user_id: UUID


class RevokeGrantResponse(StrictWorkspaceModel):
    revoked: bool
    message: str


class AuditEventResponse(StrictWorkspaceModel):
    event_id: UUID
    actor_email: str | None
    event_type: str
    target_id: UUID | None
    details: dict[str, object]
    occurred_at: datetime


class AuditListResponse(StrictWorkspaceModel):
    events: list[AuditEventResponse]


class WorkspaceIndexStatusResponse(StrictWorkspaceModel):
    state: Literal["ready", "stale", "failed"]
    required_generation: int
    active_generation: int
    failure_code: Literal["refresh_failed"] | None
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    updated_at: datetime


class WorkspaceQuestionRequest(StrictWorkspaceModel):
    question: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    as_of: date | None = None


class WorkspaceAnswerResponse(AnswerResponse):
    mode: Literal["live_model", "retrieval_only", "retrieved_excerpt"]


class WorkspaceCitationPreviewRequest(StrictWorkspaceModel):
    citation_id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    version_id: UUID
    passage_id: UUID
    content_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    as_of: date


class WorkspaceCitationPreviewResponse(StrictWorkspaceModel):
    citation: dict[str, object]
    access_checked_at: datetime
