"""Gate 04: duplicate-route resolution and ledger test-integrity negatives.

Negative ledger cases intentionally avoid suite SQLite stand-in accommodations.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from revenue_os.models.publication_ledger_compatibility import (
    PublicationLedgerCompatibility,
)
from runner_api import app
from runner_api_routers import hermes as hermes_mod
from runner_api_routers.marketing import (
    marketing_dry_run,
    marketing_generate,
    marketing_publish,
)
from src.tools.publication_ledger_guard import (
    LEDGER_AUTHORITY,
    LEDGER_GENERATION,
    LedgerState,
    PublicationLedgerDenied,
    bootstrap_publication_ledger,
    decide_publication_access,
    require_publication_ledger,
    resolve_bind_dialect,
)


def _iter_api_routes(routes: Any = None, prefix: str = ""):
    for route in app.routes if routes is None else routes:
        name = type(route).__name__
        if name == "_IncludedRouter":
            ctx = route.include_context
            yield from _iter_api_routes(
                ctx.included_router.routes, prefix + (ctx.prefix or "")
            )
            continue
        nested = getattr(route, "routes", None)
        if nested is not None and name not in {"APIRoute", "Route"}:
            yield from _iter_api_routes(
                nested, prefix + (getattr(route, "path", "") or "")
            )
            continue
        route_path = getattr(route, "path", None)
        if route_path is None:
            continue
        yield prefix + route_path, getattr(route, "methods", None), getattr(
            route, "endpoint", None
        )


def _handlers(path: str, method: str = "POST") -> list[Any]:
    matched: list[Any] = []
    for route_path, methods, endpoint in _iter_api_routes():
        route_methods = methods or set()
        if route_path == path and method.upper() in {
            m.upper() for m in route_methods
        }:
            matched.append(endpoint)
    return matched


def _private_sqlite_factory(path: Path) -> sessionmaker:
    engine = create_engine(f"sqlite:///{path}")
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def test_canonical_marketing_routes_registered_exactly_once() -> None:
    assert _handlers("/marketing/publish") == [marketing_publish]
    assert _handlers("/marketing/dry-run") == [marketing_dry_run]
    assert _handlers("/marketing/generate") == [marketing_generate]
    # No residual app-level duplicate symbols.
    import runner_api as runner_api_mod

    assert not hasattr(runner_api_mod, "_social_publisher")
    assert not hasattr(runner_api_mod, "MarketingRequest")
    assert not hasattr(runner_api_mod, "marketing_publish")


def test_hermes_http_routes_all_reject_before_side_effects() -> None:
    hermes_paths = sorted(
        {path for path, _methods, _endpoint in _iter_api_routes() if path.startswith("/api/v1/hermes")}
    )
    assert "/api/v1/hermes/qualify-contacts" in hermes_paths
    assert "/api/v1/hermes/sdr-outreach" in hermes_paths
    assert "/api/v1/hermes/goals" in hermes_paths
    for path, _methods, endpoint in _iter_api_routes():
        if not path.startswith("/api/v1/hermes"):
            continue
        assert endpoint is not None
        assert "_reject_hermes_http_execution" in endpoint.__code__.co_names, path
    assert callable(hermes_mod._reject_hermes_http_execution)


def test_hermes_goals_create_frozen_for_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    monkeypatch.setenv("RUNNER_API_KEY", "gate04-goals-service-key")
    calls = {"create": 0}

    def _boom(*_a, **_k):
        calls["create"] += 1
        raise AssertionError("create_goal invoked")

    monkeypatch.setattr("runner_api_routers.goals.create_goal", _boom)
    client = TestClient(app)
    response = client.post(
        "/api/v1/hermes/goals",
        headers={"Authorization": "Bearer gate04-goals-service-key"},
        json={"title": "Grow pipeline", "metric": "pipeline_value", "target_value": 1000},
    )
    assert response.status_code == 403, response.text
    assert calls["create"] == 0


def test_ledger_postgres_authority_denied_on_real_sqlite_bind(tmp_path: Path) -> None:
    factory = _private_sqlite_factory(tmp_path / "real_sqlite.db")
    assert resolve_bind_dialect(factory.kw["bind"]) == "sqlite"
    state = bootstrap_publication_ledger(factory)
    assert state is LedgerState.INCOMPATIBLE
    db = factory()
    try:
        assert db.get(PublicationLedgerCompatibility, 1) is None
    finally:
        db.close()
    with pytest.raises(PublicationLedgerDenied):
        require_publication_ledger(factory)


def test_ledger_postgres_authority_denied_on_unknown_dialect() -> None:
    assert (
        decide_publication_access(
            reader_generation=LEDGER_GENERATION,
            stored_generation=LEDGER_GENERATION,
            stored_authority=LEDGER_AUTHORITY,
            actual_dialect="mysterydb",
        )
        is LedgerState.INCOMPATIBLE
    )


def test_ledger_postgres_authority_unknown_when_dialect_unavailable() -> None:
    assert (
        decide_publication_access(
            reader_generation=LEDGER_GENERATION,
            stored_generation=LEDGER_GENERATION,
            stored_authority=LEDGER_AUTHORITY,
            actual_dialect=None,
        )
        is LedgerState.UNKNOWN
    )


def test_ledger_sqlite_filename_matching_suite_db_still_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filename resemblance must not produce PostgreSQL authority without dialect."""
    # Ensure suite stand-in path marker is not present in this private bind URL.
    path = tmp_path / "_revenue_os_test.db"
    factory = _private_sqlite_factory(path)
    assert resolve_bind_dialect(factory.kw["bind"]) == "sqlite"
    # Do not apply suite stand-in; exercise production resolve + bootstrap.
    from src.tools import publication_ledger_guard as guard

    # Prove stand-in is inactive for this private path even if marker name matches.
    assert "_revenue_os_test.db" in str(factory.kw["bind"].url)
    real = guard.resolve_bind_dialect(factory.kw["bind"])
    assert real == "sqlite"
    state = bootstrap_publication_ledger(factory)
    assert state is LedgerState.INCOMPATIBLE
    db = factory()
    try:
        assert db.get(PublicationLedgerCompatibility, 1) is None
    finally:
        db.close()


def test_ledger_sqlite_in_temporary_directory_denied(tmp_path: Path) -> None:
    nested = tmp_path / "nested"
    nested.mkdir(parents=True, exist_ok=True)
    factory = _private_sqlite_factory(nested / "tmp_ledger.db")
    state = bootstrap_publication_ledger(factory)
    assert state is LedgerState.INCOMPATIBLE


def test_ledger_compatibility_marker_with_wrong_dialect_denied(tmp_path: Path) -> None:
    factory = _private_sqlite_factory(tmp_path / "preseeded.db")
    engine = factory.kw["bind"]
    PublicationLedgerCompatibility.__table__.create(bind=engine, checkfirst=True)
    db = factory()
    try:
        db.add(
            PublicationLedgerCompatibility(
                singleton_id=1,
                ledger_generation=LEDGER_GENERATION,
                authority=LEDGER_AUTHORITY,
            )
        )
        db.commit()
    finally:
        db.close()
    state = bootstrap_publication_ledger(factory)
    assert state is LedgerState.INCOMPATIBLE
    with pytest.raises(PublicationLedgerDenied) as caught:
        require_publication_ledger(factory)
    assert caught.value.state is LedgerState.INCOMPATIBLE


def test_ledger_correct_dialect_incompatible_generation() -> None:
    assert (
        decide_publication_access(
            reader_generation=LEDGER_GENERATION,
            stored_generation=LEDGER_GENERATION - 1,
            stored_authority=LEDGER_AUTHORITY,
            actual_dialect="postgresql",
        )
        is LedgerState.INCOMPATIBLE
    )


def test_ledger_correct_dialect_incompatible_schema_authority() -> None:
    assert (
        decide_publication_access(
            reader_generation=LEDGER_GENERATION,
            stored_generation=LEDGER_GENERATION,
            stored_authority="sqlite",
            actual_dialect="postgresql",
        )
        is LedgerState.INCOMPATIBLE
    )


def test_ledger_mocked_postgresql_dialect_contract_only() -> None:
    """Mocked dialect evidence is not live PostgreSQL acceptance."""
    bind = MagicMock()
    bind.dialect.name = "postgresql"
    assert resolve_bind_dialect(bind) == "postgresql"
    assert (
        decide_publication_access(
            reader_generation=LEDGER_GENERATION,
            stored_generation=LEDGER_GENERATION,
            stored_authority=LEDGER_AUTHORITY,
            actual_dialect="postgresql",
        )
        is LedgerState.COMPATIBLE
    )


def test_suite_stand_in_does_not_alter_production_resolve_bind_dialect_source() -> None:
    from src.tools import publication_ledger_guard as guard

    source = Path(guard.__file__).read_text(encoding="utf-8")
    assert "TESTING" not in source
    assert "_revenue_os_test" not in source
    assert "stand-in" not in source.lower() or "Never seal" in source
    assert "def resolve_bind_dialect" in source
