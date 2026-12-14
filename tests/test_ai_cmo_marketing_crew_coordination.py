"""AI CMO ↔ MarketingCrew / GenerationCrew coordination (bounded local gate).

Synthetic data and test doubles only. No live CrewAI / paid calls.
"""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from runner_api import app

_TEST_ORG_ID = "00000000-0000-0000-0000-0000000000b1"

FAKE_REDDIT = [
    {
        "title": "Best CRM for staffing agencies?",
        "body": "Looking for recommendations",
        "subreddit": "staffing",
        "score": 42,
        "num_comments": 12,
        "url": "https://reddit.com/r/staffing/1",
        "created_utc": 1,
    },
]
FAKE_HN = [
    {
        "title": "Show HN: AI SDR agent",
        "url": "https://news.ycombinator.com/item?id=1",
        "points": 88,
        "num_comments": 30,
        "created_at": "2026-08-01",
    },
]


@pytest.fixture
def public_sources_mocked():
    with patch("revenue_os.integrations.public_sources.search_reddit", return_value=FAKE_REDDIT), patch(
        "revenue_os.integrations.public_sources.search_hackernews", return_value=FAKE_HN
    ):
        yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


class TestAuthorityPartition:
    def test_authority_map_separates_crews_and_publication(self) -> None:
        from revenue_os.services.marketing_crew_coordination import authority_map

        auth = authority_map()
        assert auth["coordinator"] == "marketing_orchestrator"
        assert auth["pack_writer"] == "MarketingCrew"
        assert auth["week_bundle_writer"] == "GenerationCrew"
        assert auth["publication_authority"] == "PublishingEngine"
        assert auth["publishes"] is False
        assert auth["approve_authorizes_publish"] is False

    def test_week_bundle_authority_does_not_overlap_packs(self) -> None:
        from revenue_os.services.marketing_crew_coordination import week_bundle_authority

        wb = week_bundle_authority()
        assert wb["writer"] == "GenerationCrew"
        assert wb["pack_writer_overlap"] is False
        assert wb["publishes"] is False


class TestCoordinatePackGeneration:
    def test_default_handoff_prevents_duplicate_and_publish(self) -> None:
        from revenue_os.services.marketing_crew_coordination import (
            coordinate_pack_generation,
        )

        result = coordinate_pack_generation(
            topic="AI staffing CRM",
            context="B2B",
            organization_id=_TEST_ORG_ID,
        )
        assert result["ok"] is True
        assert result["coordinated"] is True
        assert result["pack_writer"] == "MarketingCrew"
        assert result["week_bundle_writer"] == "GenerationCrew"
        assert result["generation_crew_invoked"] is False
        assert result["duplicate_generation_prevented"] is True
        assert result["legacy_writers_invoked"] is False
        assert result["publishes"] is False

    def test_crew_runner_double_never_touches_generation_crew(self) -> None:
        from revenue_os.services import marketing_crew_coordination as mcc

        calls: list[str] = []

        def _runner(**_kwargs):
            calls.append("marketing_crew")
            return {"ok": True, "article_id": "pack-1", "title": "T", "approval_id": "ap-1"}

        with patch.object(mcc, "WEEK_BUNDLE_WRITER", "GenerationCrew"):
            result = mcc.coordinate_pack_generation(
                topic="topic",
                organization_id=_TEST_ORG_ID,
                invoke_crew=True,
                crew_runner=_runner,
            )

        assert calls == ["marketing_crew"]
        assert result["generation_crew_invoked"] is False
        assert result["article_id"] == "pack-1"
        assert result["publishes"] is False


class TestMarketingOrchestratorCoordination:
    def test_cycle_coordinates_marketing_crew_without_publish(
        self, public_sources_mocked, revenue_db
    ) -> None:
        from revenue_os.models.marketing import MarketingCampaign
        from revenue_os.services.marketing_orchestrator import run_marketing_cycle

        with patch("revenue_os.integrations.n8n.trigger_workflow", return_value=None):
            with patch(
                "revenue_os.services.marketing_content.write_content"
            ) as write_content:
                with patch(
                    "revenue_os.services.marketing_content.draft_social_posts"
                ) as draft_social:
                    result = run_marketing_cycle(
                        business_context="B2B CRM for staffing agencies",
                        organization_id=_TEST_ORG_ID,
                    )

        assert result["ok"] is True
        write_content.assert_not_called()
        draft_social.assert_not_called()

        coord = result["stages"]["crew_coordination"]
        assert coord["pack_writer"] == "MarketingCrew"
        assert coord["week_bundle_writer"] == "GenerationCrew"
        assert coord["generation_crew_invoked"] is False
        assert coord["duplicate_generation_prevented"] is True
        assert coord["legacy_writers_invoked"] is False
        assert coord["publishes"] is False

        assert result["stages"]["content_writer"]["publishes"] is False
        assert result["stages"]["social_media"]["publishes"] is False
        assert result["authority"]["publishes"] is False
        assert result["authority"]["pack_writer"] == "MarketingCrew"

        campaign_id = result["stages"]["campaign_manager"]["campaign_id"]
        assert revenue_db.get(MarketingCampaign, uuid.UUID(campaign_id)) is not None


class TestLegacyWriterDeferred:
    def test_write_content_defaults_publish_false_and_stays_deferred(self) -> None:
        from revenue_os.services.marketing_content import write_content

        result = write_content(
            "blog post",
            "Why staffing agencies need an AI CRM",
            organization_id=_TEST_ORG_ID,
        )
        assert result["ok"] is False
        assert "Superseded" in result["reason"]
        assert result["publishes"] is False


class TestMarketingPublishFreeze:
    def test_confirmed_publish_frozen_without_social_publisher(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RUNNER_API_KEY", "coord-gate-service-key")
        calls = {"ctor": 0}

        def _ctor() -> MagicMock:
            calls["ctor"] += 1
            raise AssertionError("SocialPublisher must not construct on frozen path")

        monkeypatch.setattr("runner_api_routers.marketing._social_publisher", _ctor)

        response = client.post(
            "/marketing/publish",
            headers={"Authorization": "Bearer coord-gate-service-key"},
            json={
                "confirmed": True,
                "status_path": "output/marketing/x/08_Publish_Status.json",
            },
        )
        assert response.status_code == 403
        detail = str(response.json().get("detail") or "")
        assert "frozen" in detail.lower()
        assert calls["ctor"] == 0

    def test_generate_response_stamps_pack_authority_not_publish(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RUNNER_API_KEY", "coord-gate-service-key")

        fake = MagicMock()
        fake.returncode = 0
        fake.stdout = "ok"
        fake.stderr = ""
        monkeypatch.setattr("runner_api_routers.marketing._run", lambda *_a, **_k: fake)

        response = client.post(
            "/marketing/generate",
            headers={"Authorization": "Bearer coord-gate-service-key"},
            json={"topic": "AI CRM", "keyword": "staffing crm", "brand": "workcrew"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["pack_writer"] == "MarketingCrew"
        assert body["week_bundle_writer"] == "GenerationCrew"
        assert body["publishes"] is False
        assert body["publication_authority"] == "PublishingEngine"
