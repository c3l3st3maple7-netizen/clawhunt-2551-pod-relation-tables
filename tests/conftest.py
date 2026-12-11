from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.api import create_app
from app.models import Base
from app.stubs import (
    AuthorizationLetter,
    InMemoryAuthorizations,
    InMemoryContentCatalog,
    InMemoryMemberCompanies,
    MemberCompany,
)

ORG = uuid.UUID("00000000-0000-0000-0000-0000000e0001")
ACTIVE_MEMBER = uuid.UUID("00000000-0000-0000-0000-00000000c001")
SUSPENDED_MEMBER = uuid.UUID("00000000-0000-0000-0000-00000000c002")
SIGNED_LETTER = uuid.UUID("00000000-0000-0000-0000-00000000a001")
REVOKED_LETTER = uuid.UUID("00000000-0000-0000-0000-00000000a002")


def member_companies() -> InMemoryMemberCompanies:
    return InMemoryMemberCompanies(
        [
            MemberCompany(id=ACTIVE_MEMBER, display_name="虚构会员企业甲", status="active"),
            MemberCompany(id=SUSPENDED_MEMBER, display_name="虚构会员企业乙", status="suspended"),
        ]
    )


def authorization_letters() -> InMemoryAuthorizations:
    return InMemoryAuthorizations(
        [
            AuthorizationLetter(id=SIGNED_LETTER, subject_name="虚构嘉宾甲", status="signed"),
            AuthorizationLetter(id=REVOKED_LETTER, subject_name="虚构嘉宾乙", status="revoked"),
        ]
    )


@dataclass
class ApiHarness:
    client: TestClient
    maker: sessionmaker[Session]
    catalog: InMemoryContentCatalog

    def session(self) -> Session:
        return self.maker()


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    dsn = os.environ.get("PIC_TEST_DSN")
    if not dsn:
        pytest.skip("PIC_TEST_DSN not set — this PoC runs against real PostgreSQL 16")
    eng = create_engine(dsn, future=True)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    conn = engine.connect()
    trans = conn.begin()
    s = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield s
    finally:
        s.close()
        trans.rollback()
        conn.close()


@pytest.fixture
def api(engine: Engine) -> Iterator[ApiHarness]:
    """HTTP harness whose requests share one outer transaction, rolled back at teardown."""
    conn = engine.connect()
    trans = conn.begin()
    maker = sessionmaker(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    catalog = InMemoryContentCatalog()
    app = create_app(
        session_factory=lambda: maker(),
        directory=member_companies(),
        authorizations=authorization_letters(),
        catalog=catalog,
    )
    with TestClient(app) as client:
        yield ApiHarness(client=client, maker=maker, catalog=catalog)
    trans.rollback()
    conn.close()
