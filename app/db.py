"""Engine and session factory from the environment (no DSN is ever committed)."""

from __future__ import annotations

import os
from collections.abc import Callable

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def database_url() -> str | None:
    """``PIC_DSN`` in a deployment, ``PIC_TEST_DSN`` in tests and CI."""
    return os.environ.get("PIC_DSN") or os.environ.get("PIC_TEST_DSN")


def build_engine(url: str | None = None) -> Engine:
    dsn = url or database_url()
    if not dsn:
        raise RuntimeError("PIC_DSN (or PIC_TEST_DSN) is not set")
    return create_engine(dsn, future=True, pool_pre_ping=True)


def build_session_factory(engine: Engine) -> Callable[[], Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
