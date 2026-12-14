"""First-class MarketingCrew campaign-pack identity (MOS-AD-01).

Week identities remain ``W##``. Pack identities are path-safe
``PCK-{brand}--{slug}`` (``--`` separator) and never collide with week IDs.

Persistence: filesystem packs under ``output/marketing/{brand}/{slug}/``.
Editorial decisions reuse ``output/editorial_decisions/`` JSONL with the
pack content_id — no second approval store. ``08_Publish_Status.json``
``published{}`` is non-authoritative metadata only.

Legacy ambiguous ``PCK-{brand}-{slug}`` (single ``-`` join) is accepted only
when it uniquely matches a known MarketingCrew brand prefix; otherwise it
fails closed and never silently remaps to the wrong pack directory.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from src.marketing_crew import BRANDS, OUTPUT_FILES
from src.tools.runtime_paths import REPO_ROOT

ARTIFACT_KIND_WEEK = "weekly_content"
ARTIFACT_KIND_PACK = "campaign_pack"

PACK_ID_PREFIX = "PCK-"
# Unambiguous brand/slug join (slug tokens themselves use single '-').
PACK_ID_SEPARATOR = "--"

_TOKEN = r"[a-z0-9]+(?:-[a-z0-9]+)*"
_PACK_ID_CANONICAL_RE = re.compile(
    rf"^PCK-({_TOKEN})--({_TOKEN})$",
    re.IGNORECASE,
)
# Pre-remediation ambiguous form (no '--' separator).
_PACK_ID_LEGACY_RE = re.compile(
    rf"^PCK-({_TOKEN}(?:-{_TOKEN})+)$",
    re.IGNORECASE,
)
_WEEK_ID_RE = re.compile(r"^W\d{2}[A-Z]?$", re.IGNORECASE)

# Minimum pack surface for editorial review (fail closed if missing).
_REQUIRED_PACK_FILES = (
    "02_Blog_Article.md",
    "08_Publish_Status.json",
)


def _normalize_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")


def is_week_content_id(content_id: str) -> bool:
    return bool(_WEEK_ID_RE.match((content_id or "").strip()))


def is_pack_content_id(content_id: str) -> bool:
    raw = (content_id or "").strip()
    return bool(_PACK_ID_CANONICAL_RE.match(raw) or _PACK_ID_LEGACY_RE.match(raw))


def pack_content_id(brand: str, slug: str) -> str:
    b = _normalize_token(brand)
    s = _normalize_token(slug)
    if not b or not s:
        raise ValueError("brand and slug are required for pack content_id")
    if PACK_ID_SEPARATOR in b or PACK_ID_SEPARATOR in s:
        raise ValueError("brand/slug cannot contain the pack identity separator '--'")
    return f"{PACK_ID_PREFIX}{b}{PACK_ID_SEPARATOR}{s}".upper()


def parse_pack_content_id(content_id: str) -> tuple[str, str]:
    raw = (content_id or "").strip()
    canonical = _PACK_ID_CANONICAL_RE.match(raw)
    if canonical:
        brand = canonical.group(1).lower()
        slug = canonical.group(2).lower()
        if not brand or not slug:
            raise ValueError(f"Invalid pack content_id: {content_id!r}")
        return brand, slug

    legacy = _PACK_ID_LEGACY_RE.match(raw)
    if not legacy:
        raise ValueError(f"Invalid pack content_id: {content_id!r}")

    # Fail closed unless a unique known-brand prefix resolves the join.
    body = raw[len(PACK_ID_PREFIX) :].lower()
    matches: list[tuple[str, str]] = []
    for brand in BRANDS:
        bn = _normalize_token(brand)
        prefix = f"{bn}-"
        if body.startswith(prefix):
            slug = body[len(prefix) :]
            if slug and "--" not in slug:
                matches.append((bn, slug))
    if len(matches) == 1:
        return matches[0]
    raise ValueError(
        f"Ambiguous or unsupported legacy pack content_id: {content_id!r}"
    )

def pack_dir(brand: str, slug: str, *, repo_root: Path | None = None) -> Path:
    root = repo_root or REPO_ROOT
    return root / "output" / "marketing" / brand / slug


def read_pack_status(directory: Path) -> dict[str, Any]:
    path = directory / "08_Publish_Status.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def pack_revision_fingerprint(directory: Path) -> str:
    """Stable revision over pack files (excludes nothing authoritative for publish)."""
    digest = hashlib.sha256()
    if not directory.is_dir():
        return digest.hexdigest()
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(directory).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def pack_complete(directory: Path) -> tuple[bool, list[str]]:
    missing = [name for name in _REQUIRED_PACK_FILES if not (directory / name).is_file()]
    return (not missing, missing)


def pack_artifacts(directory: Path) -> dict[str, bool]:
    """Presence map for pack files (does not invent week artifact keys as truth)."""
    present = {name: (directory / name).is_file() for name in OUTPUT_FILES}
    # Map blog → draft-like readiness for editorial display without week conversion.
    return {
        **{f"pack:{k}": v for k, v in present.items()},
        "draft": present.get("02_Blog_Article.md", False),
        "final": present.get("02_Blog_Article.md", False),
        "seo": present.get("07_SEO_Metadata.md", False),
        "social": present.get("03_LinkedIn_Post.md", False)
        or present.get("04_Instagram_Post.md", False),
        "brief": present.get("01_Strategy_Brief.md", False),
        "checklist": False,
        "research": False,
        "design": present.get("06_Image_Prompts.md", False),
        "email": False,
    }


def assert_pack_tenant(
    status: dict[str, Any], *, organization_id: str | None
) -> None:
    """Fail closed when a tenant is in scope and pack ownership does not match."""
    if not organization_id:
        return
    owner = str(status.get("organization_id") or "").strip()
    if not owner:
        raise PermissionError(
            "Campaign pack missing organization_id; tenant-scoped access denied"
        )
    if owner != str(organization_id).strip():
        raise PermissionError("Campaign pack not in tenant scope")


def serialize_pack_item(
    *,
    brand: str,
    slug: str,
    directory: Path,
    status: dict[str, Any],
) -> dict[str, Any]:
    complete, missing = pack_complete(directory)
    cid = pack_content_id(brand, slug)
    revision = pack_revision_fingerprint(directory)
    title = str(status.get("topic") or slug)
    return {
        "content_id": cid,
        "title": title,
        "status": "Campaign Pack" if complete else "Incomplete Pack",
        "qa_status": "",
        "current_step": "Pack Review",
        "next_step": "Editorial",
        "draft_path": str((directory / "02_Blog_Article.md").as_posix())
        if (directory / "02_Blog_Article.md").is_file()
        else "",
        "qa_output_path": "",
        "final_output_path": "",
        "artifact_folder": "",
        "artifact_kind": ARTIFACT_KIND_PACK,
        "pack_brand": brand,
        "pack_slug": slug,
        "pack_root": f"output/marketing/{brand}/{slug}",
        "pack_revision": revision,
        "pack_complete": complete,
        "pack_missing": missing,
        "organization_id": str(status.get("organization_id") or ""),
        "artifacts": pack_artifacts(directory),
        # Non-authoritative pack channel flags — never publication truth.
        "pack_publish_status_meta": dict(status.get("published") or {}),
        "provenance": {
            "writer": "MarketingCrew",
            "status_file": "08_Publish_Status.json",
            "generated_at": status.get("generated_at"),
            "target_keyword": status.get("target_keyword"),
            "brand": brand,
            "slug": slug,
        },
    }


def discover_campaign_packs(
    *,
    repo_root: Path | None = None,
    organization_id: str | None = None,
) -> list[dict[str, Any]]:
    """Read-only discovery of MarketingCrew packs (tenant-filtered when scoped)."""
    root = repo_root or REPO_ROOT
    marketing = root / "output" / "marketing"
    if not marketing.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for brand_dir in sorted(p for p in marketing.iterdir() if p.is_dir()):
        brand = brand_dir.name
        if brand.startswith("."):
            continue
        for slug_dir in sorted(p for p in brand_dir.iterdir() if p.is_dir()):
            slug = slug_dir.name
            status = read_pack_status(slug_dir)
            if not status and not any(slug_dir.iterdir()):
                continue
            try:
                assert_pack_tenant(status, organization_id=organization_id)
            except PermissionError:
                continue
            # Tenant-scoped calls never surface unowned packs.
            if organization_id and not str(status.get("organization_id") or "").strip():
                continue
            try:
                items.append(
                    serialize_pack_item(
                        brand=brand, slug=slug, directory=slug_dir, status=status
                    )
                )
            except ValueError:
                continue
    return items


def load_campaign_pack(
    content_id: str,
    *,
    repo_root: Path | None = None,
    organization_id: str | None = None,
) -> dict[str, Any]:
    brand, slug = parse_pack_content_id(content_id)
    directory = pack_dir(brand, slug, repo_root=repo_root)
    if not directory.is_dir():
        raise FileNotFoundError(f"Campaign pack not found: {content_id}")
    status = read_pack_status(directory)
    assert_pack_tenant(status, organization_id=organization_id)
    if organization_id and not str(status.get("organization_id") or "").strip():
        raise PermissionError(
            "Campaign pack missing organization_id; tenant-scoped access denied"
        )
    return serialize_pack_item(
        brand=brand, slug=slug, directory=directory, status=status
    )
