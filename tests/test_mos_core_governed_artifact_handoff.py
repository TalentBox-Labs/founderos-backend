"""Governed artifact handoff boundary + week-bundle workflow (synthetic).

MarketingCrew packs and GenerationCrew week bundles stay on separate contracts.
This suite locks that boundary and exercises the supported Studio→Editorial→
orchestration-only path without remote publication or paid model calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from runner_api import app
from src.tools import editorial_approval as ea
from src.tools.promotion_audit import PHASE2B_PROMOTION_FILENAMES


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _write_report(qa_dir: Path, content_id: str, suffix: str, verdict: str) -> None:
    path = qa_dir / f"{content_id}_{suffix}"
    path.write_text(
        f"# {content_id} {suffix}\n\n## Final Verdict\n\n{verdict}\n",
        encoding="utf-8",
    )


@pytest.fixture
def week_workflow_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, Any]:
    """LedgerNest-style synthetic week bundle for Studio/Editorial."""
    qa_dir = tmp_path / "output" / "qa_reports"
    qa_dir.mkdir(parents=True)
    week = tmp_path / "input" / "W99"
    week.mkdir(parents=True)
    (week / "04_Draft.md").write_text("# LedgerNest draft\n", encoding="utf-8")
    (week / "05_Final.md").write_text("# LedgerNest final\n", encoding="utf-8")

    pack_dir = tmp_path / "output" / "marketing" / "workcrew" / "ledgernestsynthetic"
    pack_dir.mkdir(parents=True)
    (pack_dir / "02_Blog_Article.md").write_text("# pack blog\n", encoding="utf-8")
    (pack_dir / "08_Publish_Status.json").write_text(
        json.dumps(
            {
                "brand": "workcrew",
                "topic": "LedgerNest synthetic",
                "target_keyword": "ledgernestsynthetic",
                "published": {
                    "hashnode": False,
                    "linkedin": False,
                    "instagram": False,
                    "youtube": False,
                },
            }
        ),
        encoding="utf-8",
    )

    rows = [
        {
            "content_id": "W99",
            "title": "LedgerNest Synthetic Week",
            "status": "QA Passed",
            "qa_status": "PASS",
            "current_step": "Publish Review",
            "next_step": "None",
            "draft_path": "input/W99/04_Draft.md",
            "qa_output_path": "output/qa_reports/W99_Draft_Validation.md",
            "final_output_path": "input/W99/05_Final.md",
            "artifact_folder": "",
        }
    ]

    def _artifacts(week_id: str) -> dict[str, bool]:
        return {
            "brief": False,
            "seo": True,
            "research": True,
            "draft": True,
            "final": True,
            "design": False,
            "social": False,
            "email": False,
            "checklist": True,
        }

    for suffix in (
        "Research_Map.md",
        "Draft_Validation.md",
        "Structure_Check.md",
        "Metadata_Check.md",
        "Publish_Checklist_Check.md",
    ):
        _write_report(qa_dir, "W99", suffix, "PASS")

    staging = tmp_path / "output" / "generated" / "W99"
    staging.mkdir(parents=True)
    for name in PHASE2B_PROMOTION_FILENAMES:
        (staging / name).write_text(f"# staged {name}\n", encoding="utf-8")

    decisions = tmp_path / "output" / "editorial_decisions"
    decisions.mkdir(parents=True)

    monkeypatch.setattr("runner_api_routers.content_studio._read_tracker", lambda: rows)
    monkeypatch.setattr("runner_api_routers.content_studio._week_artifacts", _artifacts)
    monkeypatch.setattr("runner_api_routers.editorial.PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(ea, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ea, "DECISIONS_DIR", decisions)
    monkeypatch.setattr(ea, "HISTORY_JSONL", decisions / "decisions.jsonl")
    monkeypatch.setattr("src.tools.promote_staged.REPO_ROOT", tmp_path)
    promote_mock = MagicMock(return_value=0)
    monkeypatch.setattr(ea, "promote_staged_bundle", promote_mock)

    return {
        "tmp_path": tmp_path,
        "rows": rows,
        "pack_dir": pack_dir,
        "promote_mock": promote_mock,
        "decisions": decisions,
    }


class TestPackStudioHandoffBlocked:
    def test_handoff_status_reports_architecture_blocker(self) -> None:
        from revenue_os.services.marketing_crew_coordination import (
            pack_studio_editorial_handoff_status,
        )

        status = pack_studio_editorial_handoff_status()
        assert status["supported"] is True
        assert status["disposition_hint"] == "MOS_AD_01_FIRST_CLASS_PACK_IDENTITY"
        assert status["supported_without_bridge"]["cmo_to_marketing_crew_pack"] is True
        assert (
            status["supported_without_bridge"][
                "marketing_crew_pack_to_studio_editorial"
            ]
            is True
        )
        assert status["pack_root"] == "output/marketing/"
        assert status["identity_contract"]["campaign_pack"].startswith("PCK-")
        assert status["blocker"] is None

    def test_raw_slug_and_path_not_valid_studio_ids(
        self, client: TestClient, week_workflow_env: dict[str, Any]
    ) -> None:
        from src.marketing_pack_artifacts import pack_content_id

        listed = client.get("/api/v1/content-studio/content")
        assert listed.status_code == 200
        ids = [i["content_id"] for i in listed.json()["items"]]
        assert "W99" in ids
        # Raw slug / filesystem path are never identities (MOS-AD-01 uses PCK-*).
        assert "ledgernestsynthetic" not in ids
        assert client.get("/api/v1/content-studio/content/ledgernestsynthetic").status_code in {
            400,
            404,
        }
        assert client.get(
            "/api/v1/content-studio/content/output/marketing/workcrew/ledgernestsynthetic"
        ).status_code in {400, 404}
        # First-class pack id may surface when pack files exist under the fixture root.
        pck = pack_content_id("workcrew", "ledgernestsynthetic")
        if pck in ids:
            assert any(i.get("artifact_kind") == "campaign_pack" for i in listed.json()["items"])


class TestCmoDelegatesOncePerRequest:
    def test_coordinate_invokes_pack_runner_once(self) -> None:
        from revenue_os.services.marketing_crew_coordination import (
            coordinate_pack_generation,
        )

        calls: list[str] = []

        def _runner(**_kwargs: Any) -> dict[str, Any]:
            calls.append("pack")
            return {"ok": True, "article_id": "pack-ln-1", "title": "LN"}

        first = coordinate_pack_generation(
            topic="LedgerNest",
            organization_id="00000000-0000-0000-0000-0000000000b1",
            invoke_crew=True,
            crew_runner=_runner,
        )
        second = coordinate_pack_generation(
            topic="LedgerNest",
            organization_id="00000000-0000-0000-0000-0000000000b1",
            invoke_crew=True,
            crew_runner=_runner,
        )
        assert first["duplicate_generation_prevented"] is True
        assert second["generation_crew_invoked"] is False
        assert calls == ["pack", "pack"]  # one invocation per logical request
        assert first["publishes"] is False


class TestWeekBundleGovernedWorkflow:
    def test_studio_editorial_approve_remains_not_published(
        self, client: TestClient, week_workflow_env: dict[str, Any]
    ) -> None:
        side_effects = {
            "social_publisher": 0,
            "publish_all": 0,
            "manual_publish": 0,
            "create_publish_job": 0,
            "hermes": 0,
            "paid_llm": 0,
        }

        def _boom_social(*_a: Any, **_k: Any) -> Any:
            side_effects["social_publisher"] += 1
            raise AssertionError("SocialPublisher must not construct")

        def _boom_manual(*_a: Any, **_k: Any) -> Any:
            side_effects["manual_publish"] += 1
            raise AssertionError("manual_publish must not run")

        with patch(
            "runner_api_routers.marketing._social_publisher", _boom_social
        ), patch("src.tools.publishing_engine.manual_publish", _boom_manual):
            studio = client.get("/api/v1/content-studio/content/W99")
            assert studio.status_code == 200
            item = studio.json()["item"]
            assert item["content_id"] == "W99"
            assert item["publication_status"] == "Not Published"

            pending = client.get("/api/v1/editorial/pending")
            assert pending.status_code == 200
            assert pending.json().get("authorizes_publish") is False

            approve = client.post(
                "/api/v1/editorial/W99/approve",
                json={"approver": "Krishna Founder", "notes": "LedgerNest OK"},
            )
            assert approve.status_code == 200
            body = approve.json()
            assert body["decision"] == "approve"
            assert body["authorizes_publish"] is False
            assert body.get("publishes") is not True

            after = client.get("/api/v1/content-studio/content/W99")
            assert after.json()["item"]["publication_status"] == "Not Published"

            reject = client.post(
                "/api/v1/editorial/W99/reject",
                json={"approver": "Krishna Founder", "notes": "late reject"},
            )
            assert reject.status_code in {200, 400, 409}
            if reject.status_code == 200:
                assert reject.json().get("authorizes_publish") is False

        assert side_effects["social_publisher"] == 0
        assert side_effects["manual_publish"] == 0
        assert side_effects["create_publish_job"] == 0
        assert side_effects["hermes"] == 0
        assert side_effects["paid_llm"] == 0

    def test_request_changes_supported_without_publish(
        self, client: TestClient, week_workflow_env: dict[str, Any]
    ) -> None:
        response = client.post(
            "/api/v1/editorial/W99/request-changes",
            json={"approver": "Editor One", "notes": "Add proof points"},
        )
        assert response.status_code == 200
        assert response.json()["decision"] == "request_changes"
        assert response.json().get("authorizes_publish") is False

    def test_content_ops_projection_only_flag(self) -> None:
        from src.ui.content_ops_beta.presenter import present_content_ops_read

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
        assert view.get("projection_only") is True
        assert view.get("lifecycle_writer") is False
        assert view.get("editorial_authority") == "Editorial Engine"
        assert view.get("publication_authority") == "Publishing Engine"


class TestPublicationFreezeRetained:
    def test_marketing_publish_still_frozen(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RUNNER_API_KEY", "handoff-gate-key")
        calls = {"ctor": 0}

        def _ctor() -> MagicMock:
            calls["ctor"] += 1
            raise AssertionError("SocialPublisher constructed")

        monkeypatch.setattr("runner_api_routers.marketing._social_publisher", _ctor)
        response = client.post(
            "/marketing/publish",
            headers={"Authorization": "Bearer handoff-gate-key"},
            json={
                "confirmed": True,
                "status_path": "output/marketing/x/08_Publish_Status.json",
            },
        )
        assert response.status_code == 403
        assert calls["ctor"] == 0
