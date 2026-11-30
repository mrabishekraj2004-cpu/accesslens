from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
import pytest
from accesslens.workspaces import PostgresWorkspaceRepository
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

APP_URL = "http://127.0.0.1:5173"
API_URL = "http://127.0.0.1:8000"
AS_OF = "2027-02-01"
TEST_RUNTIME_DSN = os.getenv("ACCESSLENS_TEST_RUNTIME_DSN", "")
TEST_MIGRATION_DSN = os.getenv("ACCESSLENS_TEST_MIGRATION_DSN", "")


async def _create_authenticated_test_workspace() -> dict[str, dict[str, str]]:
    """Create real server sessions/memberships for the isolated CI browser test."""
    if not TEST_RUNTIME_DSN or not TEST_MIGRATION_DSN:
        pytest.skip("authenticated browser lifecycle requires PostgreSQL test roles")
    suffix = secrets.token_hex(6)
    admin_invite = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(days=1)
    migrator = await asyncpg.connect(TEST_MIGRATION_DSN)
    try:
        workspace_id = str(
            await migrator.fetchval(
                "SELECT accesslens.bootstrap_workspace($1, $2, $3, $4)",
                "Browser lifecycle workspace",
                f"accesslens-browser-{suffix}",
                hashlib.sha256(admin_invite.encode("utf-8")).digest(),
                expires_at,
            )
        )
    finally:
        await migrator.close()

    repository = PostgresWorkspaceRepository(TEST_RUNTIME_DSN, min_size=1, max_size=1)
    await repository.open()
    try:
        actors: dict[str, dict[str, str]] = {}
        for key, label in (
            ("admin", "Browser Admin"),
            ("old_member", "Historical Policy Member"),
            ("current_member", "Current Policy Member"),
        ):
            email = f"{key}-{suffix}@example.test"
            token = secrets.token_urlsafe(32)
            principal = await repository.complete_login(
                "https://identity.accesslens.test",
                f"{key}-{suffix}",
                email,
                label,
                token,
                datetime.now(UTC) + timedelta(hours=2),
            )
            actors[key] = {
                "user_id": principal.user_id,
                "email": email,
                "name": label,
                "session_token": token,
            }

        await repository.join_workspace(actors["admin"]["user_id"], admin_invite)
        for key in ("old_member", "current_member"):
            invite = secrets.token_urlsafe(32)
            await repository.create_invite(
                workspace_id,
                actors["admin"]["user_id"],
                invite,
                "member",
                expires_at,
                1,
            )
            await repository.join_workspace(actors[key]["user_id"], invite)
        actors["admin"]["workspace_id"] = workspace_id
        return actors
    finally:
        await repository.close()


async def _open_authenticated_page(context, session_token: str):
    await context.add_cookies(
        [
            {
                "name": "accesslens_session",
                "value": session_token,
                "url": f"{APP_URL}/api/v1",
                "httpOnly": True,
                "sameSite": "Lax",
            }
        ]
    )
    page = await context.new_page()
    await page.goto(f"{APP_URL}/?workspaceAuth=signed-in", wait_until="networkidle")
    await page.get_by_role("heading", name="Ask a policy question").wait_for()
    return page


async def _finish_recording(context, page, recording_path: Path) -> None:
    video = page.video
    await context.close()
    if video is not None:
        Path(await video.path()).replace(recording_path)


async def _publish_policy(
    page,
    *,
    version: str,
    effective_date: str,
    body: str,
    member_name: str,
) -> None:
    await page.get_by_role("button", name="Documents & versions").click()
    await page.get_by_role("heading", name="Available policy versions").wait_for()
    await page.get_by_label("Policy key").fill("travel-policy")
    await page.get_by_label("Version label").fill(version)
    await page.get_by_label("Policy title").fill("Northstar Travel Policy")
    await page.get_by_label("Effective date").fill(effective_date)
    await page.get_by_label("Policy text").fill(body)
    await page.get_by_role("button", name="Save draft").click()
    await page.get_by_role("heading", name="Publish this draft").wait_for()
    await page.get_by_role("checkbox", name=member_name).check()
    await page.get_by_role("button", name="Publish policy").click()
    await page.get_by_role("status").filter(has_text="Policy published").wait_for()


async def _rebuild_policy_index(page) -> None:
    await page.get_by_role("button", name="Search index").click()
    # Publication invalidates the workspace generation asynchronously from
    # the UI refresh; wait for the committed stale state before seeking the
    # conditional retry control.
    await page.get_by_text("Stale", exact=True).wait_for()
    await page.get_by_role("button", name="Rebuild search index").click()
    await page.get_by_text("Ready", exact=True).wait_for()


async def _ask_for_policy(page, as_of: str) -> dict:
    await page.get_by_role("button", name="Ask policies").click()
    await page.get_by_label("Ask about a policy").fill("What is the travel meal allowance?")
    await page.get_by_label("Policy date").fill(as_of)
    async with page.expect_response(
        lambda response: response.request.method == "POST"
        and response.url.endswith("/questions")
    ) as response_info:
        await page.get_by_role("button", name="Ask authorized sources").click()
    response = await response_info.value
    assert response.status == 200, await response.text()
    return await response.json()


@pytest.mark.asyncio
async def test_postgres_backed_visitor_journeys_and_responsive_layout() -> None:
    screenshots = Path("artifacts")
    screenshots.mkdir(exist_ok=True)
    recordings = screenshots / "recordings"
    recordings.mkdir(exist_ok=True)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(
            viewport={"width": 1440, "height": 1000},
            record_video_dir=str(recordings),
            record_video_size={"width": 1440, "height": 1000},
        )
        page = await context.new_page()
        await page.goto(APP_URL, wait_until="networkidle")
        capability = await page.request.get(f"{API_URL}/api/v1/demo/capabilities")
        capability_payload = await capability.json()
        assert capability.ok and capability_payload["data_mode"] == "postgresql"
        assert capability_payload["live_answers_available"] is False
        await page.get_by_role("button", name="Try the demo").click()
        await page.get_by_role("button", name="Choose a demo identity").click()
        await page.get_by_role("button", name="Lena Park", exact=False).click()
        await page.get_by_role("button", name="Continue as Lena Park").click()
        await page.get_by_role(
            "button", name="What response time should I promise for a priority support request?"
        ).click()
        await page.get_by_text("Four business hours.", exact=True).wait_for()
        assert await page.get_by_text("PREPARED DEMO ANSWER · NOT GENERATED LIVE").count() == 1
        await page.get_by_role("button", name="Open exact passage").click()
        dialog = page.get_by_role("dialog")
        await dialog.get_by_role("heading", name="Sales Playbook").wait_for()
        assert "four business hours" in (await dialog.inner_text()).lower()
        await page.screenshot(path=str(screenshots / "accesslens-desktop.png"), full_page=True)
        await page.get_by_role("button", name="Close passage preview").click()

        # J2: the same question returns different permitted prepared samples.
        await page.get_by_role("button", name="Switch profile").click()
        await page.get_by_role("button", name="Theo Kim", exact=False).click()
        await page.get_by_role("button", name="Continue as Theo Kim").click()
        j2 = "What is the 2027 travel meal allowance?"
        await page.get_by_role("button", name=j2).click()
        await page.get_by_text(
            "$95 per day for Field Deployment beta-rollout travel.", exact=True
        ).wait_for()
        await page.get_by_text("Field Deployment Supplement", exact=True).wait_for()

        # Delay an API response after the real database request has completed, then switch.
        started = asyncio.Event()
        release = asyncio.Event()

        async def hold_answer(route) -> None:
            if route.request.method == "POST" and route.request.url.endswith("/demo/answers"):
                response = await route.fetch()
                started.set()
                await release.wait()
                try:
                    await route.fulfill(response=response)
                except PlaywrightError:
                    # The UI intentionally aborts this stale response on profile switch.
                    pass
            else:
                await route.continue_()

        await page.route("**/api/v1/demo/answers", hold_answer)
        await page.get_by_role("button", name=j2).click()
        await asyncio.wait_for(started.wait(), timeout=10)
        await page.get_by_role("button", name="Switch profile").click()
        await page.get_by_role("button", name="Lena Park", exact=False).click()
        await page.get_by_role("button", name="Continue as Lena Park").click()
        await page.get_by_role("heading", name="Ask a question").wait_for()
        await page.locator(".active-profile").get_by_text("Lena Park", exact=True).wait_for()
        release.set()
        await page.unroute("**/api/v1/demo/answers", hold_answer)
        await page.wait_for_timeout(250)
        assert await page.get_by_text(
            "$95 per day for Field Deployment beta-rollout travel.", exact=True
        ).count() == 0
        assert await page.get_by_text("Field Deployment Supplement", exact=True).count() == 0

        # J2 for Lena and J3's permitted answer after an inaccessible-only abstention.
        await page.get_by_role("button", name=j2).click()
        await page.get_by_text("$60 per day for 2027 travel.", exact=True).wait_for()
        assert await page.get_by_text("Field Deployment Supplement", exact=True).count() == 0
        await page.get_by_role("button", name="On what date will bonuses be paid?").click()
        await page.get_by_role("heading", name="Not enough evidence").wait_for()
        assert await page.get_by_text("Bonus Schedule", exact=True).count() == 0

        await page.get_by_role("button", name="Switch profile").click()
        await page.get_by_role("button", name="Amina Cole", exact=False).click()
        await page.get_by_role("button", name="Continue as Amina Cole").click()
        await page.get_by_role("button", name="On what date will bonuses be paid?").click()
        await page.get_by_text("2027-03-15.", exact=True).wait_for()
        await page.get_by_text("Bonus Schedule", exact=True).wait_for()

        # Direct version and exact-citation URLs are checked by the real API under both profiles.
        request = await playwright.request.new_context(base_url=API_URL)
        try:
            theo = await request.post(
                "/api/v1/demo/answers",
                headers={"X-Demo-Profile": "THEO"},
                data={"sample_id": "J2-THEO"},
            )
            assert theo.ok
            theo_payload = await theo.json()
            field = next(
                citation
                for citation in theo_payload["citations"]
                if citation["title"] == "Field Deployment Supplement"
            )
            denied_document = await request.post(
                "/api/v1/documents/view",
                headers={"X-Demo-Profile": "LENA"},
                data={"version_id": field["version_id"], "as_of": AS_OF},
            )
            denied_preview = await request.post(
                "/api/v1/evidence/preview",
                headers={"X-Demo-Profile": "LENA"},
                data={
                    "citation_id": field["citation_id"],
                    "version_id": field["version_id"],
                    "passage_id": field["passage_id"],
                    "start_offset": field["start_offset"],
                    "end_offset": field["end_offset"],
                    "content_hash": field["content_hash"],
                    "query_date_mode": field["query_date_mode"],
                    "as_of": field["as_of"],
                },
            )
            for denied in (denied_document, denied_preview):
                assert denied.status == 404
                assert "Field Deployment" not in await denied.text()
            unknown = await request.post(
                "/api/v1/documents/view",
                headers={"X-Demo-Profile": "LENA"},
                data={
                    "version_id": "00000000-0000-0000-0000-000000000000",
                    "as_of": AS_OF,
                },
            )
            assert unknown.status == denied_document.status
            assert (await unknown.json())["error"]["code"] == (
                await denied_document.json()
            )["error"]["code"]
        finally:
            await request.dispose()

        await page.set_viewport_size({"width": 390, "height": 844})
        await page.screenshot(path=str(screenshots / "accesslens-mobile.png"), full_page=True)
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        await _finish_recording(
            context, page, recordings / "accesslens-public-demo.webm"
        )
        await browser.close()


@pytest.mark.asyncio
async def test_authenticated_policy_publish_answer_and_revoke_lifecycle() -> None:
    actors = await _create_authenticated_test_workspace()
    recordings = Path("artifacts/recordings")
    recordings.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        video_options = {
            "viewport": {"width": 1440, "height": 1000},
            "record_video_dir": str(recordings),
            "record_video_size": {"width": 1440, "height": 1000},
        }
        admin_context = await browser.new_context(**video_options)
        old_context = await browser.new_context(**video_options)
        current_context = await browser.new_context(**video_options)
        admin_page = await _open_authenticated_page(
            admin_context, actors["admin"]["session_token"]
        )
        old_page = await _open_authenticated_page(
            old_context, actors["old_member"]["session_token"]
        )
        current_page = await _open_authenticated_page(
            current_context, actors["current_member"]["session_token"]
        )
        assert await admin_page.get_by_text("ADMIN", exact=True).count() == 1
        assert await old_page.get_by_text("MEMBER", exact=True).count() == 1
        assert await current_page.get_by_text("MEMBER", exact=True).count() == 1

        # The admin creates and publishes v1 for one member only.
        await _publish_policy(
            admin_page,
            version="v1",
            effective_date="2026-01-01",
            body=(
                "For Northstar Robotics travel, the meal allowance is $55 per day. "
                "This policy applies before the 2027 revision."
            ),
            member_name=actors["old_member"]["name"],
        )
        await _rebuild_policy_index(admin_page)
        old_answer = await _ask_for_policy(old_page, "2026-06-01")
        assert old_answer["status"] == "answer"
        assert old_answer["mode"] == "retrieved_excerpt"
        assert "$55 per day" in old_answer["answer_text"]
        assert old_answer["citations"][0]["version_label"] == "v1"
        old_citation = old_answer["citations"][0]
        await old_page.get_by_role("button", name="Open cited passage").click()
        citation_dialog = old_page.get_by_role("dialog")
        await citation_dialog.get_by_role("heading", name="Northstar Travel Policy").wait_for()
        assert "$55 per day" in (await citation_dialog.inner_text())
        await citation_dialog.get_by_role("button", name="Close").click()

        # Publishing v2 grants it to the other member; v1 remains historical.
        await _publish_policy(
            admin_page,
            version="v2",
            effective_date="2027-01-01",
            body=(
                "For Northstar Robotics travel, the meal allowance is $80 per day. "
                "This revised policy applies from 2027-01-01 onward."
            ),
            member_name=actors["current_member"]["name"],
        )
        await _rebuild_policy_index(admin_page)
        denied_historical = await _ask_for_policy(current_page, "2026-06-01")
        assert denied_historical["status"] == "insufficient_evidence"
        assert denied_historical["citations"] == []
        assert "$55 per day" not in denied_historical["answer_text"]

        current_answer = await _ask_for_policy(current_page, "2027-02-01")
        assert current_answer["status"] == "answer"
        assert current_answer["mode"] == "retrieved_excerpt"
        assert "$80 per day" in current_answer["answer_text"]
        assert current_answer["citations"][0]["version_label"] == "v2"
        assert current_answer["citations"][0]["version_id"] != old_citation["version_id"]

        # Revoke v1 from its member, then follow the already-rendered citation link.
        await admin_page.get_by_role("button", name="People & grants").click()
        grant_row = admin_page.locator(".workspace-auth__grant-list article").filter(
            has_text=actors["old_member"]["email"]
        ).filter(has_text="v1")
        await grant_row.get_by_role("button", name="Revoke").click()
        await admin_page.get_by_role("status").filter(has_text="Grant revoked").wait_for()

        async with old_page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith("/citations/preview")
        ) as denied_preview_info:
            await old_page.get_by_role("button", name="Open cited passage").click()
        denied_preview = await denied_preview_info.value
        assert denied_preview.status == 404
        unavailable_dialog = old_page.get_by_role("dialog")
        await unavailable_dialog.get_by_role("heading", name="Source unavailable").wait_for()
        assert "No document details are shown" in (await unavailable_dialog.inner_text())
        assert "$55 per day" not in await old_page.locator("body").inner_text()

        # A grant change invalidates the search generation immediately. The
        # old citation is denied before the index has been rebuilt.
        await unavailable_dialog.get_by_role("button", name="Close").click()
        await old_page.get_by_role("button", name="Ask policies").click()
        await old_page.get_by_label("Ask about a policy").fill(
            "What is the travel meal allowance?"
        )
        await old_page.get_by_label("Policy date").fill("2026-06-01")
        await old_page.get_by_role("button", name="Ask authorized sources").click()
        await old_page.get_by_text(
            "This workspace’s search index is updating. Answers are paused until an administrator rebuilds it.",
            exact=True,
        ).wait_for()

        await _rebuild_policy_index(admin_page)
        rebuilt_old_answer = await _ask_for_policy(old_page, "2026-06-01")
        assert rebuilt_old_answer["status"] == "insufficient_evidence"
        assert rebuilt_old_answer["citations"] == []
        assert "$55 per day" not in rebuilt_old_answer["answer_text"]

        await admin_page.get_by_role("button", name="Audit log").click()
        await admin_page.get_by_text("Version Published", exact=True).first.wait_for()
        await admin_page.get_by_text("Grant Revoked", exact=True).wait_for()
        assert actors["admin"]["email"] in await admin_page.locator(
            ".workspace-auth__audit-list"
        ).inner_text()

        await _finish_recording(
            admin_context, admin_page, recordings / "accesslens-admin-lifecycle.webm"
        )
        await _finish_recording(
            old_context, old_page, recordings / "accesslens-member-before-after-revoke.webm"
        )
        await _finish_recording(
            current_context, current_page, recordings / "accesslens-current-policy-member.webm"
        )
        await browser.close()
