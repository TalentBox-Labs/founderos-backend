"""MOS-AD-01: first-class campaign-pack identity in Studio + Editorial."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from runner_api import app
from src.marketing_pack_artifacts import pack_content_id, pack_revision_fingerprint
from src.tools import editorial_approval as ea
from src.ui.lifecycle_status import PUBLICATION_NOT_PUBLISHED
from src.ui.content_ops_beta.presenter import present_content_ops_read

_ORG_A = "11111111-1111-1111-1111-111111111111"
_ORG_B = "22222222-2222-2222-2222-222222222222"


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _write_pack(
    root: Path,
    *,
    brand: str = "workcrew",
    slug: str = "ledgernestsynthetic",
    organization_id: str | None = _ORG_A,
    blog: str = "# LedgerNest pack\n",
    published: dict[str, bool] | None = None,
) -> Path:
    pack = root / "output" / "marketing" / brand / slug
    pack.mkdir(parents=True, exist_ok=True)
    (pack / "01_Strategy_Brief.md").write_text("# brief\n", encoding="utf-8")
    (pack / "02_Blog_Article.md").write_text(blog, encoding="utf-8")
    (pack / "03_LinkedIn_Post.md").write_text("# li\n", encoding="utf-8")
    status = {
        "brand": brand,
        "topic": "LedgerNest synthetic",
        "target_keyword": slug,
        "generated_at": "2026-12-13",
        "published": published
        or {
            "hashnode": True,
            "linkedin": True,
            "instagram": False,
            "youtube": False,
        },
    }
    if organization_id is not None:
        status["organization_id"] = organization_id
    (pack / "08_Publish_Status.json").write_text(
        json.dumps(status, indent=2), encoding="utf-8"
    )
    return pack


@pytest.fixture
def pack_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    pack = _write_pack(tmp_path)
    monkeypatch.setenv(
        "FOUNDER_OS_CONTENT_OPS_BETA_ORGANIZATION_ID", _ORG_A
    )
    monkeypatch.setattr(
        "runner_api_routers.content_studio._read_tracker",
        lambda: [
            {
                "content_id": "W99",
                "title": "Week Bundle",
                "status": "QA Passed",
                "qa_status": "PASS",
                "current_step": "Publish Review",
                "next_step": "None",
                "draft_path": "input/W99/04_Draft.md",
                "qa_output_path": "",
                "final_output_path": "",
                "artifact_folder": "",
            }
        ],
    )
    monkeypatch.setattr(
        "runner_api_routers.content_studio._week_artifacts",
        lambda _w: {
            "brief": False,
            "seo": True,
            "research": True,
            "draft": True,
            "final": True,
            "design": False,
            "social": False,
            "email": False,
            "checklist": True,
        },
    )
    monkeypatch.setattr(
        "runner_api_routers.content_studio.REPO_ROOT", tmp_path
    )
    monkeypatch.setattr("src.marketing_pack_artifacts.REPO_ROOT", tmp_path)
    decisions = tmp_path / "output" / "editorial_decisions"
    decisions.mkdir(parents=True)
    monkeypatch.setattr(ea, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ea, "DECISIONS_DIR", decisions)
    monkeypatch.setattr(ea, "HISTORY_JSONL", decisions / "decisions.jsonl")
    promote = MagicMock(return_value=0)
    monkeypatch.setattr(ea, "promote_staged_bundle", promote)
    return {"tmp_path": tmp_path, "pack": pack, "promote": promote, "decisions": decisions}


class TestIdentityContract:
    def test_pack_and_week_ids_do_not_collide(self) -> None:
        assert ea.normalize_content_id("W99") == "W99"
        cid = pack_content_id("workcrew", "ledgernestsynthetic")
        assert cid.startswith("PCK-")
        assert ea.normalize_content_id(cid) == cid
        assert ea.is_campaign_pack_id(cid)
        assert ea.is_week_bundle_id("W99")
        assert not ea.is_campaign_pack_id("W99")
        with pytest.raises(ValueError):
            ea.normalize_content_id("ledgernestsynthetic")


class TestStudioDiscovery:
    def test_list_includes_week_and_pack(
        self, client: TestClient, pack_env: dict[str, Any]
    ) -> None:
        r = client.get("/api/v1/content-studio/content")
        assert r.status_code == 200
        ids = {i["content_id"] for i in r.json()["items"]}
        assert "W99" in ids
        assert pack_content_id("workcrew", "ledgernestsynthetic") in ids
        pack_item = next(
            i
            for i in r.json()["items"]
            if i["content_id"] == pack_content_id("workcrew", "ledgernestsynthetic")
        )
        assert pack_item["artifact_kind"] == "campaign_pack"
        assert pack_item["publication_status"] == PUBLICATION_NOT_PUBLISHED

    def test_cross_tenant_pack_hidden(
        self, client: TestClient, pack_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(
            "FOUNDER_OS_CONTENT_OPS_BETA_ORGANIZATION_ID", _ORG_B
        )
        r = client.get("/api/v1/content-studio/content")
        ids = {i["content_id"] for i in r.json()["items"]}
        assert "W99" in ids
        assert pack_content_id("workcrew", "ledgernestsynthetic") not in ids
        denied = client.get(
            f"/api/v1/content-studio/content/{pack_content_id('workcrew', 'ledgernestsynthetic')}"
        )
        assert denied.status_code == 403

    def test_incomplete_pack_surfaces_safely(
        self, client: TestClient, pack_env: dict[str, Any]
    ) -> None:
        pack = pack_env["pack"]
        (pack / "02_Blog_Article.md").unlink()
        r = client.get(
            f"/api/v1/content-studio/content/{pack_content_id('workcrew', 'ledgernestsynthetic')}"
        )
        assert r.status_code == 200
        item = r.json()["item"]
        assert item["pack_complete"] is False
        assert "02_Blog_Article.md" in item["pack_missing"]


class TestEditorialPackWorkflow:
    def test_cmo_pack_studio_editorial_approve_not_published(
        self, client: TestClient, pack_env: dict[str, Any]
    ) -> None:
        from revenue_os.services.marketing_crew_coordination import (
            coordinate_pack_generation,
        )

        side = {"social": 0, "manual": 0, "promote": 0}

        def _boom_social(*_a: Any, **_k: Any) -> Any:
            side["social"] += 1
            raise AssertionError("SocialPublisher")

        def _boom_manual(*_a: Any, **_k: Any) -> Any:
            side["manual"] += 1
            raise AssertionError("manual_publish")

        coord = coordinate_pack_generation(
            topic="LedgerNest",
            organization_id=_ORG_A,
            invoke_crew=True,
            crew_runner=lambda **_k: {"ok": True, "title": "LN"},
        )
        assert coord["pack_writer"] == "MarketingCrew"
        assert coord["publishes"] is False

        cid = pack_content_id("workcrew", "ledgernestsynthetic")
        with patch(
            "runner_api_routers.marketing._social_publisher", _boom_social
        ), patch("src.tools.publishing_engine.manual_publish", _boom_manual):
            studio = client.get(f"/api/v1/content-studio/content/{cid}")
            assert studio.status_code == 200
            assert studio.json()["item"]["publication_status"] == PUBLICATION_NOT_PUBLISHED

            item = client.get(f"/api/v1/editorial/{cid}")
            assert item.status_code == 200
            body = item.json()
            assert body["artifact_kind"] == "campaign_pack"
            assert body["can_approve"] is True
            assert body["authorizes_publish"] is False

            approve = client.post(
                f"/api/v1/editorial/{cid}/approve",
                json={"approver": "Krishna Founder", "notes": "Pack OK"},
            )
            assert approve.status_code == 200
            assert approve.json()["decision"] == "approve"
            assert approve.json()["authorizes_publish"] is False
            assert approve.json()["item"]["publication_status"] == PUBLICATION_NOT_PUBLISHED
            assert approve.json()["audit_record"]["artifact_revision"]
            assert pack_env["promote"].call_count == 0

            dup = client.post(
                f"/api/v1/editorial/{cid}/approve",
                json={"approver": "Krishna Founder", "notes": "again"},
            )
            assert dup.status_code == 409

        assert side["social"] == 0
        assert side["manual"] == 0

    def test_request_changes_and_reject(
        self, client: TestClient, pack_env: dict[str, Any]
    ) -> None:
        cid = pack_content_id("workcrew", "ledgernestsynthetic")
        rc = client.post(
            f"/api/v1/editorial/{cid}/request-changes",
            json={"approver": "Editor One", "notes": "Tighten CTA"},
        )
        assert rc.status_code == 200
        assert rc.json()["decision"] == "request_changes"
        assert rc.json()["authorizes_publish"] is False

        rej = client.post(
            f"/api/v1/editorial/{cid}/reject",
            json={"approver": "Editor One", "notes": "Off brand"},
        )
        assert rej.status_code == 200
        assert rej.json()["decision"] == "reject"
        assert pack_env["promote"].call_count == 0

    def test_regenerated_pack_invalidates_stale_approval(
        self, client: TestClient, pack_env: dict[str, Any]
    ) -> None:
        cid = pack_content_id("workcrew", "ledgernestsynthetic")
        first = client.post(
            f"/api/v1/editorial/{cid}/approve",
            json={"approver": "Krishna Founder", "notes": "v1"},
        )
        assert first.status_code == 200
        rev1 = first.json()["audit_record"]["artifact_revision"]

        # Regenerate pack content → new revision; prior approve must not stick.
        (pack_env["pack"] / "02_Blog_Article.md").write_text(
            "# LedgerNest pack v2\n", encoding="utf-8"
        )
        rev2 = pack_revision_fingerprint(pack_env["pack"])
        assert rev2 != rev1

        view = client.get(f"/api/v1/editorial/{cid}")
        assert view.status_code == 200
        assert view.json()["editorial_state"] != ea.STATE_APPROVED
        assert view.json()["can_approve"] is True

        second = client.post(
            f"/api/v1/editorial/{cid}/approve",
            json={"approver": "Krishna Founder", "notes": "v2"},
        )
        assert second.status_code == 200
        assert second.json()["audit_record"]["artifact_revision"] == rev2


class TestWeekWorkflowUnchanged:
    def test_week_still_requires_staging_for_approve(
        self, client: TestClient, pack_env: dict[str, Any]
    ) -> None:
        # W99 has no staging in this fixture → approve fails closed (existing rule).
        r = client.post(
            "/api/v1/editorial/W99/approve",
            json={"approver": "Krishna Founder", "notes": "week"},
        )
        assert r.status_code == 400
        assert pack_env["promote"].call_count == 0


class TestPublicationTruthAndContentOps:
    def test_pack_published_meta_does_not_set_publication_status(
        self, client: TestClient, pack_env: dict[str, Any]
    ) -> None:
        cid = pack_content_id("workcrew", "ledgernestsynthetic")
        item = client.get(f"/api/v1/content-studio/content/{cid}").json()["item"]
        assert item["pack_publish_status_meta"]["linkedin"] is True
        assert item["publication_status"] == PUBLICATION_NOT_PUBLISHED

    def test_content_ops_projection_only(self) -> None:
        view = present_content_ops_read(
            {
                "ok": True,
                "live": True,
                "source": "content_ops_publication_truth",
                "state": "empty",
                "http_status": 200,
                "projection": {},
            }
        )
        assert view["projection_only"] is True
        assert view["lifecycle_writer"] is False


class TestPublishFreeze:
    def test_marketing_publish_frozen(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RUNNER_API_KEY", "ad01-key")
        calls = {"ctor": 0}

        def _ctor() -> MagicMock:
            calls["ctor"] += 1
            raise AssertionError("SocialPublisher")

        monkeypatch.setattr("runner_api_routers.marketing._social_publisher", _ctor)
        r = client.post(
            "/marketing/publish",
            headers={"Authorization": "Bearer ad01-key"},
            json={
                "confirmed": True,
                "status_path": "output/marketing/x/08_Publish_Status.json",
            },
        )
        assert r.status_code == 403
        assert calls["ctor"] == 0
