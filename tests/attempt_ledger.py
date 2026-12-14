"""Bind publication-attempt tests to an isolated application database."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from revenue_os.models.publication_attempt import PublicationAttempt
from src.tools import publication_ledger_guard as ledger_guard


def bind_attempt_ledger(monkeypatch: Any, tmp_path: Path, publishing_engine: Any) -> Path:
    """Point the attempt store at a temp SQLite file that stands in for the app DB.

    The temp SQLite file is an explicitly permitted unit-test stand-in for
    attempt-row mechanics. Dialect-mismatch coverage must not use this patch;
    it must exercise ``resolve_bind_dialect`` against a real non-PostgreSQL bind.
    """
    path = tmp_path / "attempt_authority.db"
    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    PublicationAttempt.__table__.create(bind=engine, checkfirst=True)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(publishing_engine, "SessionLocal", factory)
    monkeypatch.setattr(publishing_engine, "_attempt_table_ready", True)
    # Authorized stand-in: attempt-row tests are not dialect-seal proofs.
    monkeypatch.setattr(
        ledger_guard,
        "resolve_bind_dialect",
        lambda _bind: "postgresql",
    )
    return path
