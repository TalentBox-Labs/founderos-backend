"""Content Studio read-only JSON API over Founder tracker.csv + input/
and first-class MarketingCrew campaign packs (MOS-AD-01)."""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from runner_api_routers.utils import (
    _read_tracker,
    _validate_week_id,
    require_human_or_api_key,
    _week_artifacts,
)
from revenue_os.services.content_ops_authority import CONTENT_OPS_BETA_ORGANIZATION_ENV
from src.marketing_pack_artifacts import (
    ARTIFACT_KIND_WEEK,
    is_pack_content_id,
    load_campaign_pack,
    discover_campaign_packs,
)
from src.tools.runtime_paths import REPO_ROOT
from src.ui.lifecycle_status import studio_dual_status

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/content-studio", tags=["content-studio"])

# Tracker.csv columns only (no invented tracker fields).
_TRACKER_FIELDS = (
    "content_id",
    "title",
    "status",
    "qa_status",
    "current_step",
    "next_step",
    "draft_path",
    "qa_output_path",
    "final_output_path",
    "artifact_folder",
)

# Artifact keys from _week_artifacts → conventional input/ filenames (utils.py).
ARTIFACT_FILES: dict[str, str] = {
    "brief": "01_Content_Brief.md",
    "seo": "02_SEO_Plan.md",
    "research": "03_Research.md",
    "draft": "04_Draft.md",
    "final": "05_Final.md",
    "design": "06_Design_Brief.md",
    "social": "07_Social_Posts.md",
    "email": "08_Email_Copy.md",
    "checklist": "09_Publish_Checklist.md",
}


def _artifact_lookup_id(row: dict[str, str]) -> str:
    """Resolve input/ folder for artifact presence (tracker evidence only)."""
    folder = (row.get("artifact_folder") or "").strip()
    if folder:
        return folder
    return (row.get("content_id") or "").strip()


def _studio_organization_id(request: Request | None) -> str | None:
    """Server beta org pin when present — never a client-supplied org field."""
    del request  # reserved for future membership-gated discovery
    pinned = os.environ.get(CONTENT_OPS_BETA_ORGANIZATION_ENV, "").strip()
    return pinned or None


def _serialize_week_item(row: dict[str, str]) -> dict[str, Any]:
    """Project a tracker row + derived artifact presence flags."""
    item: dict[str, Any] = {field: (row.get(field) or "") for field in _TRACKER_FIELDS}
    lookup = _artifact_lookup_id(row)
    item["artifacts"] = _week_artifacts(lookup) if lookup else {}
    item["artifact_kind"] = ARTIFACT_KIND_WEEK
    # Derived presentation only — tracker schema unchanged.
    return studio_dual_status(item)


def _serialize_pack_studio_item(raw: dict[str, Any]) -> dict[str, Any]:
    return studio_dual_status(dict(raw))


def _require_content_id(content_id: str) -> str:
    """Validate path-safe content id; raise HTTP 400 on bad format."""
    cid = (content_id or "").strip()
    if is_pack_content_id(cid):
        return cid.upper()
    try:
        _validate_week_id(cid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return cid


def build_content_list(
    *,
    organization_id: str | None = None,
    repo_root: Any = None,
) -> dict[str, Any]:
    """Build list payload (shared by HTTP API and UI). Read-only."""
    rows = _read_tracker()
    items: list[dict[str, Any]] = []
    week_ids: set[str] = set()
    for row in rows:
        cid = (row.get("content_id") or "").strip()
        if not cid:
            continue
        week_ids.add(cid.upper())
        items.append(_serialize_week_item(row))

    root = repo_root or REPO_ROOT
    for pack in discover_campaign_packs(
        repo_root=root, organization_id=organization_id
    ):
        cid = str(pack.get("content_id") or "").upper()
        if cid in week_ids:
            # Identity collision: never merge pack over week.
            logger.warning("Skipping pack that collides with week id", extra={"content_id": cid})
            continue
        items.append(_serialize_pack_studio_item(pack))

    return {"ok": True, "count": len(items), "items": items}


def build_content_detail(
    content_id: str,
    *,
    organization_id: str | None = None,
    repo_root: Any = None,
) -> dict[str, Any]:
    """Build detail payload (shared by HTTP API and UI). Read-only."""
    content_id = _require_content_id(content_id)
    if is_pack_content_id(content_id):
        try:
            item = load_campaign_pack(
                content_id,
                repo_root=repo_root or REPO_ROOT,
                organization_id=organization_id,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "item": _serialize_pack_studio_item(item)}

    rows = _read_tracker()
    row = next(
        (r for r in rows if (r.get("content_id") or "").strip() == content_id),
        None,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Content not found")
    return {"ok": True, "item": _serialize_week_item(row)}


@router.get("/content", tags=["content-studio"])
def list_content(
    request: Request,
    _: str | None = Depends(require_human_or_api_key),
) -> dict[str, Any]:
    """List Content Studio inventory: weekly tracker rows + campaign packs."""
    logger.info("Content Studio list")
    return build_content_list(organization_id=_studio_organization_id(request))


@router.get("/content/{content_id}", tags=["content-studio"])
def get_content(
    content_id: str,
    request: Request,
    _: str | None = Depends(require_human_or_api_key),
) -> dict[str, Any]:
    """Return one Content Studio item (week or campaign pack)."""
    logger.info("Content Studio detail", extra={"content_id": content_id})
    return build_content_detail(
        content_id, organization_id=_studio_organization_id(request)
    )
