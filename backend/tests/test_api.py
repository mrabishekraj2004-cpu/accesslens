from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi.testclient import TestClient

from accesslens.domain import EVALUATION_DATE
from accesslens.fixtures import InMemoryFixtureRepository
from accesslens.main import create_app
from accesslens.models import ProfileId
from accesslens.rate_limit import InMemoryQuestionRateLimiter


def test_public_profiles_and_capability_are_clear_about_demo_identity() -> None:
    client = TestClient(create_app(mode="fixtures"))
    response = client.get("/api/v1/demo/profiles")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    UUID(response.headers["x-request-id"])
    assert response.headers.get("set-cookie") is None
    assert "not authenticated" in response.json()["identity_notice"]
    assert [item["profile_id"] for item in response.json()["profiles"]] == ["LENA", "THEO", "AMINA"]

    capability = client.get("/api/v1/demo/capabilities")
    assert capability.status_code == 200
    assert capability.json() == {
        "live_answers_available": False,
        "identity_mode": "public_demo_selector",
        "data_mode": "development_fixtures",
    }


def test_profile_selection_is_public_demo_selection_and_rejects_unknown_ids() -> None:
    client = TestClient(create_app(mode="fixtures"))
    selected = client.post("/api/v1/demo/profile", json={"profile_id": "THEO"})
    assert selected.status_code == 200
    assert selected.json()["profile"]["profile_id"] == "THEO"
    assert selected.headers.get("set-cookie") is None

    unknown = client.post("/api/v1/demo/profile", json={"profile_id": "OUTSIDE"})
    assert unknown.status_code == 400
    assert unknown.json()["error"]["code"] == "INVALID_PROFILE"
    assert "OUTSIDE" not in unknown.text


def test_prepared_answer_matches_frontend_contract_and_fixed_date() -> None:
    client = TestClient(create_app(mode="fixtures"))
    response = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "LENA"},
        json={"sample_id": "J1-LENA"},
    )
    payload = response.json()
    assert response.status_code == 200
    assert payload["status"] == "answer"
    assert payload["mode"] == "prepared_demo"
    assert payload["as_of"] == EVALUATION_DATE.isoformat()
    assert payload["answer_text"] == "Four business hours."
    assert payload["provenance"]["prepared_sample_id"] == "J1-LENA"
    assert payload["provenance"]["fixture_revision"]
    citation = payload["citations"][0]
    assert citation["version_id"] == "ver-sales-v3-2"
    assert citation["version_label"] == "v3.2"
    assert "four business hours" in citation["excerpt"]
    assert payload["claims"][0]["citation_ids"] == [citation["citation_id"]]
    assert payload["request_id"] == response.headers["x-request-id"]


def test_read_only_document_list_and_view_are_profile_filtered() -> None:
    client = TestClient(create_app(mode="fixtures"))
    lena_docs = client.get("/api/v1/documents", headers={"X-Demo-Profile": "LENA"})
    assert lena_docs.status_code == 200
    assert {item["version_id"] for item in lena_docs.json()["documents"]} == {
        "ver-sales-v3-2",
        "ver-travel-v1-3",
    }
    assert "ver-field-v2-1" not in lena_docs.text

    allowed_view = client.post(
        "/api/v1/documents/view",
        headers={"X-Demo-Profile": "LENA"},
        json={"version_id": "ver-sales-v3-2", "as_of": "2027-02-01"},
    )
    denied_view = client.post(
        "/api/v1/documents/view",
        headers={"X-Demo-Profile": "LENA"},
        json={"version_id": "ver-field-v2-1", "as_of": "2027-02-01"},
    )
    assert allowed_view.status_code == 200
    assert allowed_view.json()["version_label"] == "v3.2"
    assert allowed_view.json()["content"].startswith(
        "For a priority support request, provide an initial response within four business hours."
    )
    assert denied_view.status_code == 404
    assert denied_view.json()["error"]["code"] == "SOURCE_UNAVAILABLE"
    assert "Field Deployment" not in denied_view.text


def test_same_question_uses_each_selected_profile_and_never_crosses_citations() -> None:
    client = TestClient(create_app(mode="fixtures"))
    lena = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "LENA"},
        json={"sample_id": "J2-LENA"},
    ).json()
    theo = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "THEO"},
        json={"sample_id": "J2-THEO"},
    ).json()
    assert lena["answer_text"] == "$60 per day for 2027 travel."
    assert {item["version_id"] for item in lena["citations"]} == {"ver-travel-v1-3"}
    assert "$95" not in lena["answer_text"]
    assert "Field Deployment Supplement" not in str(lena["citations"])
    assert "$95 per day" in theo["answer_text"]
    assert {item["version_id"] for item in theo["citations"]} == {
        "ver-field-v2-1",
        "ver-travel-v1-3",
    }


def test_insufficient_evidence_does_not_hint_at_people_ops_source() -> None:
    client = TestClient(create_app(mode="fixtures"))
    lena = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "LENA"},
        json={"sample_id": "J3-LENA"},
    ).json()
    amina = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "AMINA"},
        json={"sample_id": "J3-AMINA"},
    ).json()
    assert lena["status"] == "insufficient_evidence"
    assert lena["citations"] == []
    assert "Bonus" not in str(lena)
    assert "2027-03-15" not in str(lena)
    assert amina["answer_text"] == "2027-03-15."
    assert amina["citations"][0]["version_id"] == "ver-bonus-v1-0"


def test_preview_rechecks_access_and_returns_exact_version_only() -> None:
    client = TestClient(create_app(mode="fixtures"))
    answer = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "LENA"},
        json={"sample_id": "J1-LENA"},
    ).json()
    citation = answer["citations"][0]
    body = {
        key: citation[key]
        for key in (
            "citation_id",
            "version_id",
            "passage_id",
            "start_offset",
            "end_offset",
            "content_hash",
            "query_date_mode",
            "as_of",
        )
    }
    preview = client.post("/api/v1/evidence/preview", headers={"X-Demo-Profile": "LENA"}, json=body)
    assert preview.status_code == 200
    assert preview.json()["title"] == "Sales Playbook"
    assert preview.json()["version_label"] == "v3.2"
    assert preview.json()["excerpt"] == citation["excerpt"]

    denied = client.post("/api/v1/evidence/preview", headers={"X-Demo-Profile": "THEO"}, json=body)
    unknown_body = {**body, "version_id": "unknown-version", "passage_id": "unknown-passage"}
    unknown = client.post(
        "/api/v1/evidence/preview",
        headers={"X-Demo-Profile": "THEO"},
        json=unknown_body,
    )
    assert denied.status_code == 404
    assert unknown.status_code == 404
    assert denied.json()["error"]["code"] == "SOURCE_UNAVAILABLE"
    assert denied.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert "Sales Playbook" not in denied.text
    assert citation["version_id"] not in denied.text


def test_revocation_stale_version_and_deletion_fail_closed() -> None:
    repository = InMemoryFixtureRepository()
    client = TestClient(create_app(repository=repository))
    answer = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "LENA"},
        json={"sample_id": "J1-LENA"},
    ).json()
    citation = answer["citations"][0]
    body = {
        key: citation[key]
        for key in (
            "citation_id",
            "version_id",
            "passage_id",
            "start_offset",
            "end_offset",
            "content_hash",
            "query_date_mode",
            "as_of",
        )
    }

    repository.revoke(ProfileId.LENA, citation["version_id"])
    blocked_during_rebuild = client.post(
        "/api/v1/evidence/preview", headers={"X-Demo-Profile": "LENA"}, json=body
    )
    assert blocked_during_rebuild.status_code == 503
    assert blocked_during_rebuild.json()["error"]["code"] == "INDEX_NOT_READY"
    repository.complete_rebuild()
    revoked = client.post("/api/v1/evidence/preview", headers={"X-Demo-Profile": "LENA"}, json=body)
    assert revoked.status_code == 404
    assert revoked.json()["error"]["code"] == "SOURCE_UNAVAILABLE"
    visible_samples = client.get("/api/v1/demo/samples", headers={"X-Demo-Profile": "LENA"}).json()[
        "samples"
    ]
    assert all(sample["sample_id"] != "J1-LENA" for sample in visible_samples)
    reused = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "LENA"},
        json={"sample_id": "J1-LENA"},
    )
    assert reused.status_code == 400
    assert "Sales Playbook" not in reused.text

    repository = InMemoryFixtureRepository()
    client = TestClient(create_app(repository=repository))
    repository.supersede("ver-sales-v3-2", date(2026, 12, 31))
    repository.complete_rebuild()
    stale = client.post("/api/v1/evidence/preview", headers={"X-Demo-Profile": "LENA"}, json=body)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "CITATION_STALE"
    assert "Sales Playbook" not in stale.text
    assert citation["excerpt"] not in stale.text
    forged = client.post(
        "/api/v1/evidence/preview",
        headers={"X-Demo-Profile": "LENA"},
        json={**body, "citation_id": "forged-citation-id"},
    )
    assert forged.status_code == 404
    assert forged.json()["error"]["code"] == "SOURCE_UNAVAILABLE"

    repository = InMemoryFixtureRepository()
    client = TestClient(create_app(repository=repository))
    repository.delete("ver-sales-v3-2")
    repository.complete_rebuild()
    deleted = client.post("/api/v1/evidence/preview", headers={"X-Demo-Profile": "LENA"}, json=body)
    assert deleted.status_code == 404
    assert deleted.json()["error"]["code"] == "SOURCE_UNAVAILABLE"


def test_unknown_identity_missing_header_and_unknown_sample_are_safe() -> None:
    client = TestClient(create_app(mode="fixtures"))
    no_header = client.get("/api/v1/demo/samples")
    invalid_header = client.get("/api/v1/demo/samples", headers={"X-Demo-Profile": "GUEST"})
    unknown_sample = client.post(
        "/api/v1/demo/answers",
        headers={"X-Demo-Profile": "LENA"},
        json={"sample_id": "not-a-sample"},
    )
    assert no_header.status_code == invalid_header.status_code == 400
    assert no_header.json()["error"]["code"] == "INVALID_PROFILE"
    assert invalid_header.json()["error"]["code"] == "INVALID_PROFILE"
    assert unknown_sample.status_code == 400
    assert unknown_sample.json()["error"]["code"] == "INVALID_REQUEST"
    assert "not-a-sample" not in unknown_sample.text


def test_default_runtime_fails_closed_and_has_no_public_admin_routes() -> None:
    client = TestClient(create_app())
    capability = client.get("/api/v1/demo/capabilities").json()
    samples = client.get("/api/v1/demo/samples", headers={"X-Demo-Profile": "LENA"})
    health = client.get("/api/v1/healthz")
    admin = client.post("/api/v1/access/grants", json={"profile_id": "LENA"})
    assert capability["live_answers_available"] is False
    assert capability["identity_mode"] == "public_demo_selector"
    assert capability["data_mode"] == "unavailable"
    assert samples.status_code == 503
    assert samples.json()["error"]["code"] == "INDEX_NOT_READY"
    assert health.json() == {"status": "ok"}
    assert "ready" not in health.text
    assert admin.status_code == 404


def test_question_bounds_and_body_size_have_stable_errors() -> None:
    client = TestClient(create_app(mode="fixtures"))
    too_long = client.post(
        "/api/v1/questions",
        headers={"X-Demo-Profile": "LENA"},
        json={"question": "a" * 2_001, "mode": "live"},
    )
    too_large_body = client.post(
        "/api/v1/demo/profile",
        content=b"{" + b" " * (16 * 1024) + b"}",
        headers={"content-type": "application/json"},
    )
    assert too_long.status_code == 413
    assert too_long.json()["error"]["code"] == "REQUEST_TOO_LARGE"
    assert too_large_body.status_code == 413
    assert too_large_body.json()["error"]["code"] == "REQUEST_TOO_LARGE"


def test_question_rate_limit_uses_ip_not_selectable_profile() -> None:
    client = TestClient(
        create_app(mode="fixtures", limiter=InMemoryQuestionRateLimiter(secret=b"test-secret"))
    )
    responses = [
        client.post(
            "/api/v1/questions",
            headers={"X-Demo-Profile": "LENA" if index % 2 else "THEO"},
            json={"question": "What does the travel policy say?", "mode": "live"},
        )
        for index in range(6)
    ]
    assert all(response.status_code == 503 for response in responses[:5])
    assert responses[-1].status_code == 429
    assert responses[-1].json()["error"]["code"] == "RATE_LIMITED"
    assert int(responses[-1].headers["retry-after"]) > 0


def test_api_does_not_expose_query_or_profile_header_in_error_or_response_logs(caplog) -> None:
    client = TestClient(create_app(mode="fixtures"))
    secret_question = "synthetic private question marker"
    response = client.post(
        "/api/v1/questions",
        headers={"X-Demo-Profile": "LENA"},
        json={"question": secret_question, "mode": "live"},
    )
    assert response.status_code == 503
    assert secret_question not in response.text
    assert "X-Demo-Profile" not in caplog.text
    assert secret_question not in caplog.text
