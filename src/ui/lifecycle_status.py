"""Presentation helpers for independent editorial vs publication status.

Derived view fields only — does not mutate tracker schema, Editorial SoT,
or Publishing SoT. Editorial approval never implies publication (FDR-003).
"""

from __future__ import annotations

from typing import Any

PUBLICATION_NOT_PUBLISHED = "Not Published"
PUBLICATION_OWNER = "Publishing Engine"
EDITORIAL_OWNER = "Editorial Engine"
STUDIO_OWNER = "Content Studio"


def studio_dual_status(item: dict[str, Any]) -> dict[str, Any]:
    """Attach dual-status presentation to a Content Studio inventory item."""
    pipeline = str(item.get("status") or "").strip() or "—"
    return {
        **item,
        "pipeline_status": pipeline,
        "editorial_status": pipeline,
        "editorial_status_owner": STUDIO_OWNER,
        "publication_status": PUBLICATION_NOT_PUBLISHED,
        "publication_status_owner": PUBLICATION_OWNER,
        "authorizes_publish": False,
        "dual_status_note": (
            "Tracker/pipeline status is independent of publication. "
            "Content Studio never authorizes publish."
        ),
    }


def editorial_dual_status(item: dict[str, Any]) -> dict[str, Any]:
    """Attach dual-status presentation to an Editorial item."""
    editorial = str(item.get("editorial_state") or "").strip() or "—"
    authorizes = bool(item.get("authorizes_publish"))
    # FDR-003: editorial surfaces never present approval as publication.
    publication = PUBLICATION_NOT_PUBLISHED
    return {
        **item,
        "editorial_status": editorial,
        "editorial_status_owner": EDITORIAL_OWNER,
        "publication_status": publication,
        "publication_status_owner": PUBLICATION_OWNER,
        "authorizes_publish": authorizes,
        "dual_status_note": (
            "Editorial approval does not authorize publication (FDR-003)."
        ),
    }


def publishing_dual_status(job: dict[str, Any]) -> dict[str, Any]:
    """Attach dual-status presentation to a Publishing job."""
    editorial = str(job.get("editorial_phase") or "").strip() or "Editorial prerequisite required"
    publication = str(job.get("state") or "").strip() or "—"
    return {
        **job,
        "editorial_status": editorial,
        "editorial_status_owner": EDITORIAL_OWNER,
        "publication_status": publication,
        "publication_status_owner": PUBLICATION_OWNER,
        "dual_status_note": (
            "Publication job state is owned by Publishing Engine. "
            "Editorial phase is prerequisite context only."
        ),
    }
