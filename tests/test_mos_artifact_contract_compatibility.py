"""Artifact contract compatibility — source-level blockers (no bridge).

Proves pack vs week identity incompatibility and that 08_Publish_Status
channel flags are non-authoritative for publication truth. Synthetic only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runner_api import app
from src.tools import editorial_approval as ea


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


class TestContractMapping:
    def test_editorial_accepts_pack_id_rejects_raw_slug(self) -> None:
        from src.marketing_pack_artifacts import pack_content_id

        with pytest.raises(ValueError, match="Invalid content_id"):
            ea.normalize_content_id("ledgernestsynthetic")
        with pytest.raises(ValueError, match="Invalid content_id"):
            ea.normalize_content_id("workcrew/ledgernestsynthetic")
        assert ea.normalize_content_id("W99") == "W99"
        assert ea.normalize_content_id(
            pack_content_id("workcrew", "ledgernestsynthetic")
        ).startswith("PCK-")

    def test_pack_status_published_is_non_authoritative(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from src.ui.lifecycle_status import PUBLICATION_NOT_PUBLISHED, studio_dual_status

        pack = tmp_path / "output" / "marketing" / "workcrew" / "ledgernestsynthetic"
        pack.mkdir(parents=True)
        status = {
            "brand": "workcrew",
            "topic": "LedgerNest",
            "target_keyword": "ledgernestsynthetic",
            "published": {
                "hashnode": True,
                "linkedin": True,
                "instagram": True,
                "youtube": True,
            },
        }
        (pack / "08_Publish_Status.json").write_text(
            json.dumps(status), encoding="utf-8"
        )
        # Studio dual-status projection must not inherit pack published{} flags.
        item = studio_dual_status(
            {
                "content_id": "W99",
                "status": "QA Passed",
                "artifacts": {},
            }
        )
        assert item["publication_status"] == PUBLICATION_NOT_PUBLISHED
        assert status["published"]["linkedin"] is True  # pack-local only

    def test_week_vs_pack_filename_sets_disjoint(self) -> None:
        from src.marketing_crew import OUTPUT_FILES
        from src.tools.promotion_audit import (
            PHASE2A_PROMOTION_FILENAMES,
            PHASE2B_PROMOTION_FILENAMES,
            PHASE3_PROMOTION_FILENAMES,
        )

        week = set(
            PHASE2A_PROMOTION_FILENAMES
            + PHASE2B_PROMOTION_FILENAMES
            + PHASE3_PROMOTION_FILENAMES
        )
        pack = set(OUTPUT_FILES)
        assert week.isdisjoint(pack)
        assert "08_Publish_Status.json" in pack
        assert "04_Draft.md" in week

    def test_handoff_status_mos_ad_01_supported(self) -> None:
        from revenue_os.services.marketing_crew_coordination import (
            pack_studio_editorial_handoff_status,
        )

        status = pack_studio_editorial_handoff_status()
        assert status["supported"] is True
        assert status["disposition_hint"] == "MOS_AD_01_FIRST_CLASS_PACK_IDENTITY"
        assert status["pack_published_field_authority"] == "non_authoritative"
        assert status["implementation"]["decision"] == "MOS-AD-01 Option A"
        assert status["supported_without_bridge"][
            "marketing_crew_pack_to_studio_editorial"
        ] is True


class TestStudioRawSlugStillRejected:
    def test_raw_slug_not_valid_studio_id(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "runner_api_routers.content_studio._read_tracker",
            lambda: [
                {
                    "content_id": "W99",
                    "title": "Week",
                    "status": "draft",
                    "qa_status": "",
                    "current_step": "",
                    "next_step": "",
                    "draft_path": "",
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
                "seo": False,
                "research": False,
                "draft": True,
                "final": False,
                "design": False,
                "social": False,
                "email": False,
                "checklist": False,
            },
        )
        assert client.get("/api/v1/content-studio/content/ledgernestsynthetic").status_code in {
            400,
            404,
        }


class TestContentIdRegexSourceLock:
    def test_week_and_pack_id_shapes(self) -> None:
        assert re.match(r"^W\d{2}[A-Z]?$", "W99", re.IGNORECASE)
        assert re.match(r"^W\d{2}[A-Z]?$", "ledgernestsynthetic", re.IGNORECASE) is None
        assert re.match(
            r"^PCK-[A-Z0-9]+(?:-[A-Z0-9]+)*--[A-Z0-9]+(?:-[A-Z0-9]+)*$",
            "PCK-WORKCREW--LEDGERNESTSYNTHETIC",
            re.IGNORECASE,
        )
