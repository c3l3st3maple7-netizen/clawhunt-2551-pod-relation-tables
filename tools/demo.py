"""End-to-end demo of the three relation tables against a real PostgreSQL.

    sh scripts/pg_start.sh && . ./scripts/env.sh && python tools/demo.py

It recreates the schema in the database named by PIC_DSN/PIC_TEST_DSN, then drives the HTTP
surface in-process: chapters (valid and invalid), six related items and the refused seventh,
a member guest and a non-member guest with and without an authorization letter.
"""

from __future__ import annotations

import json
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api import create_app
from app.db import build_engine, build_session_factory
from app.models import Base, EpisodeGuest, EpisodeRelatedItem, PodcastEpisode
from app.stubs import (
    AuthorizationLetter,
    InMemoryAuthorizations,
    InMemoryContentCatalog,
    InMemoryMemberCompanies,
    MemberCompany,
)

ORG = uuid.uuid5(uuid.NAMESPACE_URL, "org:demo")
MEMBER = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
LETTER = uuid.UUID("00000000-0000-0000-0000-0000000000b1")


def show(label: str, response: object) -> None:
    status = response.status_code  # type: ignore[attr-defined]
    body = json.dumps(response.json(), ensure_ascii=False)  # type: ignore[attr-defined]
    print(f"- {label}: HTTP {status} {body[:260]}")


def main() -> int:
    engine = build_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    maker = build_session_factory(engine)

    with maker() as session:
        episode = PodcastEpisode(org_id=ORG, title="虚构节目 · 第 1 期", duration_sec=1800)
        session.add(episode)
        session.commit()
        episode_id = episode.id

    catalog = InMemoryContentCatalog()
    event_id, course_id = uuid.uuid4(), uuid.uuid4()
    catalog.add("event", event_id, "虚构秋季会员活动")
    catalog.add("course", course_id, "虚构增长课程")
    app = create_app(
        session_factory=maker,
        directory=InMemoryMemberCompanies([MemberCompany(MEMBER, "虚构会员企业甲", "active")]),
        authorizations=InMemoryAuthorizations([AuthorizationLetter(LETTER, "虚构嘉宾乙", "signed")]),
        catalog=catalog,
    )
    client = TestClient(app)
    print(f"episode {episode_id} · PostgreSQL 16")

    show(
        "chapters (valid)",
        client.post(
            f"/api/v1/episodes/{episode_id}/chapters",
            json={
                "chapters": [
                    {"start_sec": 0, "title": "开场"},
                    {"start_sec": 480, "title": "主题分享", "summary": "虚构简介"},
                    {"start_sec": 1200, "title": "问答"},
                ]
            },
        ),
    )
    show(
        "chapters (first not 0 · duplicate · descending · beyond duration)",
        client.post(
            f"/api/v1/episodes/{episode_id}/chapters",
            json={
                "chapters": [
                    {"start_sec": 60, "title": "开场"},
                    {"start_sec": 900, "title": "甲"},
                    {"start_sec": 900, "title": "乙"},
                    {"start_sec": 2000, "title": "超出"},
                ]
            },
        ),
    )

    items = [{"item_type": "event", "item_id": str(event_id), "sort_order": 0}]
    items += [
        {"item_type": "course", "item_id": str(uuid.uuid4()), "sort_order": index} for index in range(1, 6)
    ]
    show("related items (6)", client.post(f"/api/v1/episodes/{episode_id}/related-items", json={"items": items}))
    show(
        "related items (7th)",
        client.post(
            f"/api/v1/episodes/{episode_id}/related-items",
            json={"items": [{"item_type": "opportunity", "item_id": str(uuid.uuid4()), "sort_order": 6}]},
        ),
    )

    show(
        "guests (member + non-member with a signed letter)",
        client.post(
            f"/api/v1/episodes/{episode_id}/guests",
            json={
                "guests": [
                    {"member_company_id": str(MEMBER), "guest_display_name": "虚构嘉宾甲", "role": "host"},
                    {"guest_display_name": "虚构嘉宾乙", "authorization_id": str(LETTER), "role": "onstage"},
                ]
            },
        ),
    )
    show(
        "guests (non-member without a letter)",
        client.post(
            f"/api/v1/episodes/{episode_id}/guests",
            json={"guests": [{"guest_display_name": "虚构嘉宾丙"}]},
        ),
    )

    show("related items (read back through the stub)", client.get(f"/api/v1/episodes/{episode_id}/related-items"))

    with maker() as session:
        stored = session.execute(
            select(func.count()).select_from(EpisodeRelatedItem).where(EpisodeRelatedItem.episode_id == episode_id)
        ).scalar_one()
        guests = session.execute(
            select(func.count()).select_from(EpisodeGuest).where(EpisodeGuest.episode_id == episode_id)
        ).scalar_one()
    print(f"after the refusals: related_items={stored} (still 6), guests={guests} (still 2)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
