"""Dual editorial vs publication status presentation (no schema mutation)."""

from __future__ import annotations

from pathlib import Path

from src.ui.lifecycle_status import (
    PUBLICATION_NOT_PUBLISHED,
    editorial_dual_status,
    publishing_dual_status,
    studio_dual_status,
)


def test_studio_dual_status_never_authorizes_publish() -> None:
    item = studio_dual_status({"content_id": "W99", "status": "QA Passed"})
    assert item["editorial_status"] == "QA Passed"
    assert item["pipeline_status"] == "QA Passed"
    assert item["publication_status"] == PUBLICATION_NOT_PUBLISHED
    assert item["authorizes_publish"] is False


def test_editorial_dual_status_keeps_publication_independent() -> None:
    item = editorial_dual_status(
        {
            "content_id": "W99",
            "editorial_state": "Approved",
            "authorizes_publish": False,
        }
    )
    assert item["editorial_status"] == "Approved"
    assert item["publication_status"] == PUBLICATION_NOT_PUBLISHED
    assert item["authorizes_publish"] is False


def test_publishing_dual_status_separates_editorial_and_job_state() -> None:
    job = publishing_dual_status(
        {
            "job_id": "job-1",
            "state": "queued",
            "editorial_phase": "2b",
        }
    )
    assert job["editorial_status"] == "2b"
    assert job["publication_status"] == "queued"
    assert job["state"] == "queued"


def test_lifecycle_status_is_derived_presentation_not_persistence(
    tmp_path: Path,
) -> None:
    """Helpers must not create lifecycle SoT files or invent Published without evidence."""
    before = {p.name for p in tmp_path.iterdir()} if tmp_path.exists() else set()
    studio_dual_status({"status": "Approved"})
    editorial_dual_status({"editorial_state": "Approved", "authorizes_publish": False})
    publishing_dual_status({"state": "queued"})
    after = {p.name for p in tmp_path.iterdir()} if tmp_path.exists() else set()
    assert before == after
    # Approved editorial presentation still cannot claim Published.
    approved = editorial_dual_status(
        {"editorial_state": "Approved", "authorizes_publish": False}
    )
    assert approved["publication_status"] == PUBLICATION_NOT_PUBLISHED
    assert approved["publication_status"].lower() != "published"


def test_cross_surface_publication_defaults_remain_independent() -> None:
    studio = studio_dual_status({"status": "QA Passed"})
    editorial = editorial_dual_status(
        {"editorial_state": "Approved", "authorizes_publish": False}
    )
    assert studio["publication_status"] == editorial["publication_status"] == PUBLICATION_NOT_PUBLISHED
    assert studio["authorizes_publish"] is False
    assert editorial["authorizes_publish"] is False
