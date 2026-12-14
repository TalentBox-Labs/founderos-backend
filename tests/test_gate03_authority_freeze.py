"""Gate 03: SocialPublisher HTTP freeze, Hermes HTTP freeze, ledger dialect seal.

Asserts publishers, deal creation, outreach, and network transports are not
invoked on denied paths. Uses synthetic identity fixtures only.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from revenue_os.auth import hash_password
from revenue_os.models.organization import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationStatus,
)
from revenue_os.models.publication_ledger_compatibility import (
    PublicationLedgerCompatibility,
)
from revenue_os.models.user import User
from revenue_os.services.content_ops_authority import CONTENT_OPS_BETA_ORGANIZATION_ENV
import revenue_os.services.tenant_resolution as tenant_resolution_mod
import runner_api_routers.identity as identity_mod
from runner_api import app
from src.tools import publishing_engine as pe
from src.tools.publication_ledger_guard import (
    LEDGER_AUTHORITY,
    LEDGER_GENERATION,
    LedgerState,
    PublicationLedgerDenied,
    bootstrap_publication_ledger,
    decide_publication_access,
    inspect_publication_ledger_contract,
    require_publication_ledger,
    resolve_bind_dialect,
)
from tests.attempt_ledger import bind_attempt_ledger

_PASSWORD = "Gate03AuthorityFreeze1!"
_NAME = "Gate03 Human Approver"
_SERVICE_KEY = "gate03-service-key-not-secret"


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture()
def identity_db(monkeypatch: pytest.MonkeyPatch) -> sessionmaker:
    from revenue_os.database import engine

    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(identity_mod, "SessionLocal", session_factory)
    monkeypatch.setattr(tenant_resolution_mod, "SessionLocal", session_factory)
    return session_factory


def _user(db) -> tuple[User, str]:
    email = f"g03-{uuid.uuid4().hex}@talentbox.invalid"
    user = User(
        email=email,
        hashed_password=hash_password(_PASSWORD),
        full_name=_NAME,
        role="owner",
        is_active=1,
    )
    db.add(user)
    db.flush()
    return user, email


def _org(db, label: str) -> Organization:
    org = Organization(
        name=label,
        slug=f"{label}-{uuid.uuid4().hex[:8]}",
        status=OrganizationStatus.ACTIVE,
    )
    db.add(org)
    db.flush()
    return org


def _member(db, user: User, org: Organization, role: str = "owner") -> None:
    db.add(
        OrganizationMembership(
            user_id=user.id,
            organization_id=org.id,
            role=role,
            status=MembershipStatus.ACTIVE,
        )
    )


def _login(client: TestClient, email: str) -> None:
    response = client.post(
        "/api/v1/identity/login",
        json={"email": email, "password": _PASSWORD},
    )
    assert response.status_code == 200, response.text


def _beta_human(
    client: TestClient,
    identity_db: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> str:
    monkeypatch.delenv("RUNNER_API_KEY", raising=False)
    monkeypatch.setenv("FOUNDER_OS_REQUIRE_LOGIN", "1")
    db = identity_db()
    try:
        user, email = _user(db)
        org = _org(db, "beta")
        _member(db, user, org)
        db.commit()
        org_id = str(org.id)
    finally:
        db.close()
    monkeypatch.setenv(CONTENT_OPS_BETA_ORGANIZATION_ENV, org_id)
    _login(client, email)
    return org_id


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


def _route_handlers(path: str, method: str = "POST") -> list[Any]:
    matched: list[Any] = []
    for route_path, methods, endpoint in _iter_api_routes():
        route_methods = methods or set()
        if route_path == path and method.upper() in {
            m.upper() for m in route_methods
        }:
            matched.append(endpoint)
    return matched


# ── WP-02 / C2 SocialPublisher ───────────────────────────────────────────────


def test_marketing_publish_route_is_registered_exactly_once() -> None:
    handlers = _route_handlers("/marketing/publish")
    assert len(handlers) == 1, (
        f"expected exactly one POST /marketing/publish; got {len(handlers)}"
    )
    from runner_api_routers.marketing import marketing_publish as canonical

    assert handlers[0] is canonical


def test_anonymous_marketing_publish_denied_without_publisher(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RUNNER_API_KEY", raising=False)
    calls = {"ctor": 0, "publish_all": 0, "urlopen": 0}

    def _ctor() -> Any:
        calls["ctor"] += 1
        raise AssertionError("anonymous reached SocialPublisher")

    monkeypatch.setattr("runner_api_routers.marketing._social_publisher", _ctor)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("network")),
    )

    response = client.post(
        "/marketing/publish",
        json={
            "confirmed": True,
            "status_path": "output/marketing/x/08_Publish_Status.json",
        },
    )
    assert response.status_code in {401, 403}
    assert calls["ctor"] == 0
    assert calls["publish_all"] == 0


def test_service_marketing_publish_denied_without_publisher(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUNNER_API_KEY", _SERVICE_KEY)
    calls = {"ctor": 0}

    def _ctor() -> Any:
        calls["ctor"] += 1
        raise AssertionError("service reached SocialPublisher")

    monkeypatch.setattr("runner_api_routers.marketing._social_publisher", _ctor)

    response = client.post(
        "/marketing/publish",
        headers={"Authorization": f"Bearer {_SERVICE_KEY}"},
        json={
            "confirmed": True,
            "status_path": "output/marketing/x/08_Publish_Status.json",
        },
    )
    assert response.status_code == 403
    assert calls["ctor"] == 0


def test_human_confirmed_marketing_publish_frozen_without_side_effects(
    client: TestClient,
    identity_db: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _beta_human(client, identity_db, monkeypatch)
    calls = {"ctor": 0, "publish_all": 0, "urlopen": 0}

    class _BoomPublisher:
        def publish_all(self, *_a, **_k):
            calls["publish_all"] += 1
            raise AssertionError("publish_all invoked")

        def dry_run(self, *_a, **_k):
            return {"ok": True, "preview": True}

    def _ctor() -> Any:
        calls["ctor"] += 1
        return _BoomPublisher()

    def _urlopen(*_a, **_k):
        calls["urlopen"] += 1
        raise AssertionError("network invoked")

    monkeypatch.setattr("runner_api_routers.marketing._social_publisher", _ctor)
    monkeypatch.setattr("urllib.request.urlopen", _urlopen)

    response = client.post(
        "/marketing/publish",
        json={
            "confirmed": True,
            "status_path": "output/marketing/x/08_Publish_Status.json",
            "instagram_image_url": "https://example.invalid/x.jpg",
        },
    )
    assert response.status_code == 403, response.text
    body = response.json()
    assert body.get("ok") is not True
    detail = str(body.get("detail") or body)
    assert "frozen" in detail.lower() or "publishing engine" in detail.lower()
    assert calls["ctor"] == 0
    assert calls["publish_all"] == 0
    assert calls["urlopen"] == 0


def test_human_confirmed_false_still_does_not_publish(
    client: TestClient,
    identity_db: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _beta_human(client, identity_db, monkeypatch)
    calls = {"ctor": 0}

    def _ctor() -> Any:
        calls["ctor"] += 1
        raise AssertionError("publisher constructed")

    monkeypatch.setattr("runner_api_routers.marketing._social_publisher", _ctor)

    response = client.post(
        "/marketing/publish",
        json={
            "confirmed": False,
            "status_path": "output/marketing/x/08_Publish_Status.json",
        },
    )
    assert response.status_code in {400, 403}
    assert calls["ctor"] == 0


def test_marketing_dry_run_remains_non_sending(
    client: TestClient,
    identity_db: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _beta_human(client, identity_db, monkeypatch)
    status = tmp_path / "08_Publish_Status.json"
    status.write_text(
        '{"published":{"hashnode":false,"linkedin":false,"instagram":false,"youtube":false}}',
        encoding="utf-8",
    )
    calls = {"publish_all": 0, "urlopen": 0}

    class _Preview:
        def dry_run(self, status_path: str) -> dict[str, Any]:
            return {"ok": True, "preview": True, "status_path": status_path}

        def publish_all(self, *_a, **_k):
            calls["publish_all"] += 1
            raise AssertionError("dry-run must not publish")

    monkeypatch.setattr(
        "runner_api_routers.marketing._social_publisher", lambda: _Preview()
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("network")),
    )

    response = client.post(
        "/marketing/dry-run",
        json={"status_path": str(status)},
    )
    assert response.status_code == 200, response.text
    assert response.json().get("ok") is True
    assert response.json().get("ok") is not False or "error" not in response.json()
    assert calls["publish_all"] == 0
    assert calls["urlopen"] == 0


def test_editorial_approve_still_available_for_human(
    client: TestClient,
    identity_db: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _beta_human(client, identity_db, monkeypatch)
    seen: dict[str, str] = {}

    def _capture(content_id: str, decision: str, body) -> dict[str, bool]:
        seen["decision"] = decision
        return {"ok": True}

    monkeypatch.setattr("runner_api_routers.editorial._run_decision", _capture)
    response = client.post(
        "/api/v1/editorial/W99/approve",
        json={"approver": "Ignored", "notes": "n", "phase": "2b"},
    )
    assert response.status_code == 200, response.text
    assert seen["decision"] == "approve"


# ── WP-03 / C1 Hermes ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/api/v1/hermes/qualify-contacts", {"contact_ids": [str(uuid.uuid4())]}),
        (
            "/api/v1/hermes/sdr-outreach",
            {"contact_id": str(uuid.uuid4()), "use_llm": True},
        ),
    ],
)
def test_hermes_mutations_frozen_for_anonymous(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path: str, payload: dict
) -> None:
    monkeypatch.delenv("RUNNER_API_KEY", raising=False)
    response = client.post(path, json=payload)
    assert response.status_code in {401, 403}


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/api/v1/hermes/qualify-contacts", {"contact_ids": [str(uuid.uuid4())]}),
        (
            "/api/v1/hermes/sdr-outreach",
            {"contact_id": str(uuid.uuid4()), "use_llm": True},
        ),
    ],
)
def test_hermes_mutations_frozen_for_valid_service(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path: str, payload: dict
) -> None:
    monkeypatch.setenv("RUNNER_API_KEY", _SERVICE_KEY)
    deals = {"n": 0}
    outreach = {"n": 0}

    def _deal(*_a, **_k):
        deals["n"] += 1
        raise AssertionError("create_deal_from_contact invoked")

    class _SDR:
        def run_sdr_outreach(self, **_k):
            outreach["n"] += 1
            raise AssertionError("SDRCrew invoked")

    monkeypatch.setattr(
        "runner_api_routers.hermes.create_deal_from_contact", _deal
    )
    monkeypatch.setattr("runner_api_routers.hermes.SDRCrew", _SDR)

    response = client.post(
        path,
        headers={"Authorization": f"Bearer {_SERVICE_KEY}"},
        json=payload,
    )
    assert response.status_code == 403, response.text
    assert deals["n"] == 0
    assert outreach["n"] == 0
    assert "frozen" in str(response.json().get("detail", "")).lower()


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/api/v1/hermes/qualify-contacts", {"contact_ids": [str(uuid.uuid4())]}),
        (
            "/api/v1/hermes/sdr-outreach",
            {"contact_id": str(uuid.uuid4()), "use_llm": False},
        ),
    ],
)
def test_hermes_mutations_frozen_for_human(
    client: TestClient,
    identity_db: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    payload: dict,
) -> None:
    _beta_human(client, identity_db, monkeypatch)
    deals = {"n": 0}

    def _deal(*_a, **_k):
        deals["n"] += 1
        raise AssertionError("deal create")

    monkeypatch.setattr(
        "runner_api_routers.hermes.create_deal_from_contact", _deal
    )
    response = client.post(path, json=payload)
    assert response.status_code == 403, response.text
    assert deals["n"] == 0


def test_hermes_unscoped_reads_fail_closed_for_service(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUNNER_API_KEY", _SERVICE_KEY)
    headers = {"Authorization": f"Bearer {_SERVICE_KEY}"}
    for path in (
        "/api/v1/hermes/lead-scores",
        "/api/v1/hermes/score-distribution",
        "/api/v1/hermes/pipeline-health",
        "/api/v1/hermes/pipeline-forecast",
        "/api/v1/hermes/deals-at-risk",
        "/api/v1/hermes/revenue-summary",
    ):
        response = client.get(path, headers=headers)
        assert response.status_code == 403, (path, response.text)


def test_hermes_planner_deal_create_still_prohibited() -> None:
    from revenue_os.services.acp1_autonomous_boundary import hermes_action_allowed

    assert hermes_action_allowed("create_deals_for_qualified") is False


# ── WP-04 / C6 ledger dialect ────────────────────────────────────────────────


def test_decide_access_denies_postgresql_authority_on_sqlite_dialect() -> None:
    assert (
        decide_publication_access(
            reader_generation=LEDGER_GENERATION,
            stored_generation=LEDGER_GENERATION,
            stored_authority=LEDGER_AUTHORITY,
            actual_dialect="sqlite",
        )
        is LedgerState.INCOMPATIBLE
    )


def test_decide_access_unknown_when_dialect_unavailable() -> None:
    assert (
        decide_publication_access(
            reader_generation=LEDGER_GENERATION,
            stored_generation=LEDGER_GENERATION,
            stored_authority=LEDGER_AUTHORITY,
            actual_dialect=None,
        )
        is LedgerState.UNKNOWN
    )


def test_decide_access_allows_matching_postgresql_dialect() -> None:
    assert (
        decide_publication_access(
            reader_generation=LEDGER_GENERATION,
            stored_generation=LEDGER_GENERATION,
            stored_authority=LEDGER_AUTHORITY,
            actual_dialect="postgresql",
        )
        is LedgerState.COMPATIBLE
    )


def test_sqlite_bind_cannot_seal_postgresql_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "ledger.db"
    engine = create_engine(f"sqlite:///{path}")
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    assert resolve_bind_dialect(engine) == "sqlite"

    state = bootstrap_publication_ledger(factory)
    assert state in {LedgerState.INCOMPATIBLE, LedgerState.UNKNOWN}
    db = factory()
    try:
        row = db.get(PublicationLedgerCompatibility, 1)
        assert row is None
    finally:
        db.close()

    with pytest.raises(PublicationLedgerDenied) as caught:
        require_publication_ledger(factory)
    assert caught.value.state in {LedgerState.INCOMPATIBLE, LedgerState.UNKNOWN}

    contract = inspect_publication_ledger_contract(factory)
    assert contract["publication_access"] == "DENY"
    assert contract["authority"] != LEDGER_AUTHORITY or contract["ledger_state"] != (
        LedgerState.COMPATIBLE.value
    )
    assert contract["sqlite_authority"] is False


def test_authorized_sqlite_stand_in_still_supports_attempt_tests(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Existing attempt-ledger unit tests remain permitted via explicit stand-in."""
    publishing = tmp_path / "output" / "publishing"
    publishing.mkdir(parents=True)
    monkeypatch.setattr(pe, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(pe, "PUBLISHING_DIR", publishing)
    monkeypatch.setattr(pe, "JOBS_JSONL", publishing / "jobs.jsonl")
    monkeypatch.setattr(pe, "AUDIT_JSONL", publishing / "audit.jsonl")
    monkeypatch.setattr(pe, "JOBS_DIR", publishing / "jobs")
    bind_attempt_ledger(monkeypatch, tmp_path, pe)
    assert bootstrap_publication_ledger(pe.SessionLocal) is LedgerState.COMPATIBLE
