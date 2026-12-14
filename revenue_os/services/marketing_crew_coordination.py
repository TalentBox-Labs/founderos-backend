"""AI CMO ↔ MarketingCrew / GenerationCrew coordination.

Authority map (Architecture v2.2 — D4):
- AI CMO (`marketing_orchestrator`) coordinates; does not write packs or week
  bundles; never publishes.
- MarketingCrew is the sole multi-channel pack writer.
- GenerationCrew is the sole week-bundle writer for Studio → Editorial.
- Publishing Engine is the sole publication lifecycle authority
  (approve ≠ publish; FDR-003).

This module prevents duplicate generation and competing lifecycle writers
without introducing new HTTP APIs or live LLM spend by default.
"""

from __future__ import annotations

from typing import Any, Callable

COORDINATOR = "marketing_orchestrator"
PACK_WRITER = "MarketingCrew"
WEEK_BUNDLE_WRITER = "GenerationCrew"
PUBLICATION_AUTHORITY = "PublishingEngine"

# Legacy RevenueOS writers superseded by MarketingCrew (kept deferred).
LEGACY_PACK_WRITERS = (
    "content_writer_agent",
    "linkedin_content_agent",
    "social_media_agent",
)


def authority_map() -> dict[str, Any]:
    """Return the frozen authority partition for CMO / crews / publication."""
    return {
        "coordinator": COORDINATOR,
        "pack_writer": PACK_WRITER,
        "week_bundle_writer": WEEK_BUNDLE_WRITER,
        "publication_authority": PUBLICATION_AUTHORITY,
        "legacy_pack_writers_deferred": list(LEGACY_PACK_WRITERS),
        "publishes": False,
        "approve_authorizes_publish": False,
    }


def coordinate_pack_generation(
    *,
    topic: str,
    context: str = "",
    organization_id: str,
    invoke_crew: bool = False,
    crew_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Coordinate MarketingCrew as the sole pack writer for a CMO cycle stage.

    Default path is synthetic / bounded: records the handoff, refuses to invoke
    GenerationCrew, and never authorizes publish. Live MarketingCrew execution
    is opt-in via ``invoke_crew`` + ``crew_runner`` (tests inject doubles).
    """
    del organization_id  # reserved for future tenant-scoped pack paths

    if invoke_crew and crew_runner is not None:
        pack = crew_runner(topic=topic, context=context) or {}
        return {
            "ok": bool(pack.get("ok", True)),
            "coordinated": True,
            "pack_writer": PACK_WRITER,
            "week_bundle_writer": WEEK_BUNDLE_WRITER,
            "generation_crew_invoked": False,
            "duplicate_generation_prevented": True,
            "legacy_writers_invoked": False,
            "publishes": False,
            "publication_authority": PUBLICATION_AUTHORITY,
            "topic": topic,
            "context": context,
            "article_id": pack.get("article_id"),
            "title": pack.get("title"),
            "approval_id": pack.get("approval_id"),
            "pack": pack,
        }

    return {
        "ok": True,
        "coordinated": True,
        "pack_writer": PACK_WRITER,
        "week_bundle_writer": WEEK_BUNDLE_WRITER,
        "generation_crew_invoked": False,
        "duplicate_generation_prevented": True,
        "legacy_writers_invoked": False,
        "publishes": False,
        "publication_authority": PUBLICATION_AUTHORITY,
        "topic": topic,
        "context": context,
        "article_id": None,
        "title": None,
        "approval_id": None,
        "note": (
            "AI CMO coordinated MarketingCrew pack handoff; GenerationCrew not "
            "invoked; publication deferred to Publishing Engine."
        ),
    }


def week_bundle_authority() -> dict[str, Any]:
    """GenerationCrew ownership for Studio/Editorial week bundles."""
    return {
        "writer": WEEK_BUNDLE_WRITER,
        "path_pattern": "input/{week}/",
        "consumers": ("ContentStudio", "EditorialEngine"),
        "pack_writer_overlap": False,
        "publishes": False,
    }


def pack_studio_editorial_handoff_status() -> dict[str, Any]:
    """Report MOS-AD-01 first-class pack identity support in Studio/Editorial."""
    return {
        "supported": True,
        "disposition_hint": "MOS_AD_01_FIRST_CLASS_PACK_IDENTITY",
        "identity_contract": {
            "weekly_content": "W##",
            "campaign_pack": "PCK-{brand}--{slug}",
            "collision": "impossible_by_prefix_and_separator",
        },
        "pack_writer": PACK_WRITER,
        "pack_root": "output/marketing/",
        "pack_status_file": "08_Publish_Status.json",
        "pack_identity": "PCK-{brand}--{slug} (preserves brand/slug provenance)",
        "week_bundle_writer": WEEK_BUNDLE_WRITER,
        "studio_identity": "tracker W## + discovered PCK-* packs",
        "studio_artifact_root": "input/{week}/ | output/marketing/{brand}/{slug}/",
        "editorial_identity": "normalize_content_id accepts W## and PCK-*",
        "content_ops": "projection_only",
        "publication_authority": PUBLICATION_AUTHORITY,
        "pack_published_field_authority": "non_authoritative",
        "publishes": False,
        "rejected_approaches": {
            "deterministic_week_promotion": (
                "Rejected under MOS-AD-01: no silent slug→week conversion; "
                "packs stay first-class."
            ),
        },
        "source_blockers": [],
        "blocker": None,
        "supported_without_bridge": {
            "cmo_to_marketing_crew_pack": True,
            "generation_crew_week_to_studio_editorial": True,
            "editorial_approve_not_publish": True,
            "publishing_job_create_orchestration_only": True,
            "marketing_crew_pack_to_studio_editorial": True,
        },
        "implementation": {
            "decision": "MOS-AD-01 Option A",
            "module": "src/marketing_pack_artifacts.py",
            "approval_store": "output/editorial_decisions/ (shared JSONL)",
            "week_promote_on_pack_approve": False,
            "pack_published_field_authority": "non_authoritative",
            "revision_binding": "artifact_revision sha256 on decision records",
        },
    }
