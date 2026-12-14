"""Consolidated acceptance — material security/lifecycle assertions (MOS-AD-01).

Test-only. No production remediation in this gate.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from runner_api import app
from src.marketing_crew import BRANDS
from src.marketing_pack_artifacts import (
    load_campaign_pack,
    pack_content_id,
    parse_pack_content_id,
)
from src.tools import editorial_approval as ea
from src.ui.lifecycle_status import PUBLICATION_NOT_PUBLISHED

_ORG_A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_ORG_B = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _pack(
    root: Path,
    *,
    brand: str,
    slug: str,
    organization_id: str | None = _ORG_A,
    body: str = "# body\n",
) -> Path:
    d = root / "output" / "marketing" / brand / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "02_Blog_Article.md").write_text(body, encoding="utf-8")
    status: dict[str, Any] = {
        "brand": brand,
        "topic": slug,
        "target_keyword": slug,
        "published": {"linkedin": True},
    }
    if organization_id is not None:
        status["organization_id"] = organization_id
    (d / "08_Publish_Status.json").write_text(json.dumps(status), encoding="utf-8")
    return d


class TestIdentitySeparation:
    def test_authorized_brands_round_trip(self) -> None:
        for brand in BRANDS:
            cid = pack_content_id(brand, "ledgernestsynthetic")
            b, s = parse_pack_content_id(cid)
            assert (b, s) == (brand, "ledgernestsynthetic")
            assert ea.is_campaign_pack_id(cid)
            assert not ea.is_week_bundle_id(cid)

    def test_week_and_pack_prefixes_never_collide(self) -> None:
        assert ea.normalize_content_id("W12") == "W12"
        assert ea.normalize_content_id(pack_content_id("workcrew", "w12")) != "W12"

    def test_hyphenated_brand_slug_delimiter_round_trip(self) -> None:
        """Material: brand/slug must round-trip without delimiter ambiguity."""
        brand, slug = "work-crew", "ledger-nest"
        cid = pack_content_id(brand, slug)
        assert "--" in cid
        parsed = parse_pack_content_id(cid)
        assert parsed == (brand, slug), (
            f"delimiter ambiguity: {brand!r}/{slug!r} -> {cid} -> {parsed!r} "
            f"(src/marketing_pack_artifacts.py pack_content_id/parse_pack_content_id)"
        )

    def test_distinct_brand_slug_pairs_do_not_collide(self) -> None:
        a = pack_content_id("a-b", "c")
        b = pack_content_id("a", "b-c")
        assert a != b
        assert parse_pack_content_id(a) == ("a-b", "c")
        assert parse_pack_content_id(b) == ("a", "b-c")

    def test_legacy_known_brand_resolves_uniquely(self) -> None:
        # Pre-remediation form for hyphen-free known brand remains readable.
        legacy = "PCK-WORKCREW-LEDGERNESTSYNTHETIC"
        assert parse_pack_content_id(legacy) == ("workcrew", "ledgernestsynthetic")

    def test_legacy_ambiguous_hyphenated_brand_fails_closed(self) -> None:
        with pytest.raises(ValueError, match="Ambiguous|unsupported legacy"):
            parse_pack_content_id("PCK-WORK-CREW-X")


class TestTenantIsolationIdenticalSlug:
    def test_same_brand_slug_different_tenants(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Physical paths are brand/slug (not org-partitioned). Tenant isolation
        # must rely on organization_id in status, not path uniqueness.
        _pack(tmp_path, brand="workcrew", slug="sharedslug", organization_id=_ORG_A)
        monkeypatch.setattr("src.marketing_pack_artifacts.REPO_ROOT", tmp_path)
        monkeypatch.setattr("runner_api_routers.content_studio.REPO_ROOT", tmp_path)
        monkeypatch.setattr(
            "runner_api_routers.content_studio._read_tracker", lambda: []
        )
        monkeypatch.setenv("FOUNDER_OS_CONTENT_OPS_BETA_ORGANIZATION_ID", _ORG_A)
        cid = pack_content_id("workcrew", "sharedslug")
        ok = client.get(f"/api/v1/content-studio/content/{cid}")
        assert ok.status_code == 200
        monkeypatch.setenv("FOUNDER_OS_CONTENT_OPS_BETA_ORGANIZATION_ID", _ORG_B)
        denied = client.get(f"/api/v1/content-studio/content/{cid}")
        assert denied.status_code == 403
        with pytest.raises(PermissionError):
            load_campaign_pack(cid, repo_root=tmp_path, organization_id=_ORG_B)


class TestUnsafeIdentifiers:
    def test_path_traversal_content_ids_rejected(self, client: TestClient) -> None:
        for bad in (
            "../W99",
            "..%2fW99",
            "W99/../W98",
            "PCK-../../etc",
            "PCK-workcrew/../x",
        ):
            r = client.get(f"/api/v1/content-studio/content/{bad}")
            assert r.status_code in {400, 404, 422}, bad

    def test_malformed_pack_status_fails_safe(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        d = tmp_path / "output" / "marketing" / "workcrew" / "badstatus"
        d.mkdir(parents=True)
        (d / "02_Blog_Article.md").write_text("# x\n", encoding="utf-8")
        (d / "08_Publish_Status.json").write_text("{not-json", encoding="utf-8")
        monkeypatch.setattr("src.marketing_pack_artifacts.REPO_ROOT", tmp_path)
        monkeypatch.setattr("runner_api_routers.content_studio.REPO_ROOT", tmp_path)
        monkeypatch.setattr(
            "runner_api_routers.content_studio._read_tracker", lambda: []
        )
        monkeypatch.delenv("FOUNDER_OS_CONTENT_OPS_BETA_ORGANIZATION_ID", raising=False)
        cid = pack_content_id("workcrew", "badstatus")
        # Unscoped: malformed status → empty org → still listed or detailable without crash.
        r = client.get(f"/api/v1/content-studio/content/{cid}")
        assert r.status_code in {200, 404}
        if r.status_code == 200:
            assert r.json()["item"]["publication_status"] == PUBLICATION_NOT_PUBLISHED


class TestRevisionAndConcurrency:
    def test_revision_change_during_decision_binding(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pack = _pack(tmp_path, brand="workcrew", slug="revpack")
        decisions = tmp_path / "output" / "editorial_decisions"
        decisions.mkdir(parents=True)
        monkeypatch.setattr(ea, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(ea, "DECISIONS_DIR", decisions)
        monkeypatch.setattr(ea, "HISTORY_JSONL", decisions / "decisions.jsonl")
        cid = pack_content_id("workcrew", "revpack")
        from src.marketing_pack_artifacts import pack_revision_fingerprint

        rev1 = pack_revision_fingerprint(pack)
        ea.apply_decision(
            content_id=cid,
            decision=ea.DECISION_APPROVE,
            approver="Krishna Founder",
            phase="pack",
            artifact_kind="campaign_pack",
            artifact_revision=rev1,
            pack_root=f"output/marketing/workcrew/revpack",
            pack_complete=True,
            artifacts={"draft": True, "final": True},
            readiness_summary="campaign_pack_complete",
            validation_passed=True,
        )
        (pack / "02_Blog_Article.md").write_text("# changed\n", encoding="utf-8")
        rev2 = pack_revision_fingerprint(pack)
        assert rev2 != rev1
        view = ea.build_item_view(
            content_id=cid,
            title="x",
            artifacts={"draft": True, "final": True},
            artifact_kind="campaign_pack",
            artifact_revision=rev2,
            pack_root="output/marketing/workcrew/revpack",
            pack_complete=True,
            readiness={"readiness_summary": "campaign_pack_complete", "validation_passed": True},
        )
        assert view["editorial_state"] != ea.STATE_APPROVED
        assert view["can_approve"] is True
        assert view["authorizes_publish"] is False

    def test_concurrent_append_decision_jsonl_integrity(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        decisions = tmp_path / "output" / "editorial_decisions"
        decisions.mkdir(parents=True)
        monkeypatch.setattr(ea, "DECISIONS_DIR", decisions)
        monkeypatch.setattr(ea, "HISTORY_JSONL", decisions / "decisions.jsonl")
        errors: list[BaseException] = []

        def _write(i: int) -> None:
            try:
                ea.append_decision(
                    {
                        "schema_version": 1,
                        "decision_id": f"d-{i}",
                        "content_id": "W99",
                        "phase": "2b",
                        "decision": "reject",
                        "approver": "Human",
                        "authorizes_publish": False,
                    }
                )
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=_write, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []
        lines = [
            ln
            for ln in (decisions / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        assert len(lines) == 20
        for ln in lines:
            json.loads(ln)


class TestInvalidTransitionsAndCrossSurface:
    def test_pack_approve_does_not_set_publication(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        decisions = tmp_path / "output" / "editorial_decisions"
        decisions.mkdir(parents=True)
        monkeypatch.setattr(ea, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(ea, "DECISIONS_DIR", decisions)
        monkeypatch.setattr(ea, "HISTORY_JSONL", decisions / "decisions.jsonl")
        cid = pack_content_id("founder", "x")
        result = ea.apply_decision(
            content_id=cid,
            decision=ea.DECISION_APPROVE,
            approver="Krishna Founder",
            phase="pack",
            artifact_kind="campaign_pack",
            artifact_revision="abc",
            pack_complete=True,
            pack_root="output/marketing/founder/x",
            artifacts={"draft": True},
            validation_passed=True,
            readiness_summary="campaign_pack_complete",
        )
        assert result["record"]["authorizes_publish"] is False
        assert result["record"]["promotion"].get("publishes") is False
        assert result["record"]["promotion"].get("pack_review_only") is True

    def test_ai_approver_still_forbidden_on_packs(self) -> None:
        with pytest.raises(PermissionError):
            ea.apply_decision(
                content_id=pack_content_id("workcrew", "x"),
                decision=ea.DECISION_APPROVE,
                approver="AI",
                phase="pack",
                artifact_kind="campaign_pack",
                artifact_revision="abc",
                pack_complete=True,
            )
