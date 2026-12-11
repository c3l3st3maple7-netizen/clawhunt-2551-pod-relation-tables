from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select

from app.models import EpisodeChapter, EpisodeGuest, EpisodeRelatedItem, PodcastEpisode
from tests.conftest import ACTIVE_MEMBER, ORG, SIGNED_LETTER, ApiHarness


def _episode(api: ApiHarness, duration_sec: int = 1800) -> uuid.UUID:
    with api.session() as session:
        episode = PodcastEpisode(org_id=ORG, title="虚构节目", duration_sec=duration_sec)
        session.add(episode)
        session.commit()
        return episode.id


def _count(api: ApiHarness, model: Any, episode_id: uuid.UUID) -> int:
    with api.session() as session:
        return int(
            session.execute(
                select(func.count())
                .select_from(model)
                .where(model.episode_id == episode_id, model.deleted_at.is_(None))
            ).scalar_one()
        )


def test_healthz(api: ApiHarness) -> None:
    assert api.client.get("/healthz").json() == {"status": "ok"}


def test_valid_chapters_are_stored_with_their_sort_order(api: ApiHarness) -> None:
    episode_id = _episode(api)
    response = api.client.post(
        f"/api/v1/episodes/{episode_id}/chapters",
        json={
            "chapters": [
                {"start_sec": 0, "title": "开场"},
                {"start_sec": 300, "title": "第一部分", "summary": "虚构简介"},
            ]
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [chapter["sort_order"] for chapter in body["chapters"]] == [0, 1]
    assert _count(api, EpisodeChapter, episode_id) == 2


def test_all_four_chapter_error_classes_answer_422_and_write_nothing(api: ApiHarness) -> None:
    episode_id = _episode(api)
    response = api.client.post(
        f"/api/v1/episodes/{episode_id}/chapters",
        json={
            "chapters": [
                {"start_sec": 30, "title": "开场"},
                {"start_sec": 600, "title": "甲"},
                {"start_sec": 600, "title": "乙"},
                {"start_sec": 2000, "title": "超出"},
            ]
        },
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "CHAPTER_VALIDATION_FAILED"
    codes = {error["code"] for error in detail["errors"]}
    assert {"FIRST_NOT_ZERO", "NOT_ASCENDING", "DUPLICATE_START", "EXCEEDS_DURATION"} <= codes
    assert all(error["row"] >= 1 for error in detail["errors"])
    assert _count(api, EpisodeChapter, episode_id) == 0


def test_chapter_duration_comes_from_the_stored_episode(api: ApiHarness) -> None:
    episode_id = _episode(api, duration_sec=600)
    response = api.client.post(
        f"/api/v1/episodes/{episode_id}/chapters",
        json={"chapters": [{"start_sec": 0, "title": "开场"}, {"start_sec": 600, "title": "超出"}]},
    )
    assert response.status_code == 422
    assert {error["code"] for error in response.json()["detail"]["errors"]} == {"EXCEEDS_DURATION"}


def test_six_related_items_are_accepted_and_the_seventh_answers_422(api: ApiHarness) -> None:
    episode_id = _episode(api)
    six = [{"item_type": "event", "item_id": str(uuid.uuid4()), "sort_order": index} for index in range(6)]
    first = api.client.post(f"/api/v1/episodes/{episode_id}/related-items", json={"items": six})
    assert first.status_code == 201, first.text
    assert _count(api, EpisodeRelatedItem, episode_id) == 6

    seventh = api.client.post(
        f"/api/v1/episodes/{episode_id}/related-items",
        json={"items": [{"item_type": "course", "item_id": str(uuid.uuid4()), "sort_order": 6}]},
    )
    assert seventh.status_code == 422, seventh.text
    detail = seventh.json()["detail"]
    assert detail["code"] == "RELATED_ITEMS_LIMIT"
    assert detail["limit"] == 6 and detail["count"] == 7
    assert _count(api, EpisodeRelatedItem, episode_id) == 6


def test_a_rejected_batch_leaves_the_stored_rows_untouched(api: ApiHarness) -> None:
    episode_id = _episode(api)
    four = [{"item_type": "event", "item_id": str(uuid.uuid4()), "sort_order": index} for index in range(4)]
    assert api.client.post(f"/api/v1/episodes/{episode_id}/related-items", json={"items": four}).status_code == 201

    three = [{"item_type": "course", "item_id": str(uuid.uuid4()), "sort_order": index} for index in range(3)]
    response = api.client.post(f"/api/v1/episodes/{episode_id}/related-items", json={"items": three})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "RELATED_ITEMS_LIMIT"
    assert _count(api, EpisodeRelatedItem, episode_id) == 4


def test_a_duplicate_target_inside_one_batch_answers_422_and_writes_nothing(api: ApiHarness) -> None:
    episode_id = _episode(api)
    target = str(uuid.uuid4())
    response = api.client.post(
        f"/api/v1/episodes/{episode_id}/related-items",
        json={
            "items": [
                {"item_type": "opportunity", "item_id": target, "sort_order": 0},
                {"item_type": "opportunity", "item_id": target, "sort_order": 1},
            ]
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "DUPLICATE_RELATED_ITEM"
    assert _count(api, EpisodeRelatedItem, episode_id) == 0


def test_related_items_are_read_back_through_the_content_stub(api: ApiHarness) -> None:
    episode_id = _episode(api)
    known = uuid.uuid4()
    unknown = uuid.uuid4()
    api.catalog.add("event", known, "虚构秋季活动")
    assert api.client.post(
        f"/api/v1/episodes/{episode_id}/related-items",
        json={
            "items": [
                {"item_type": "event", "item_id": str(known), "sort_order": 0},
                {"item_type": "course", "item_id": str(unknown), "sort_order": 1},
            ]
        },
    ).status_code == 201

    body = api.client.get(f"/api/v1/episodes/{episode_id}/related-items").json()
    assert body["limit"] == 6
    first, second = body["items"]
    assert (first["title"], first["resolved"]) == ("虚构秋季活动", True)
    assert (second["title"], second["resolved"]) == (None, False)


def test_member_guest_is_created_and_a_non_member_without_a_letter_is_refused(api: ApiHarness) -> None:
    episode_id = _episode(api)
    created = api.client.post(
        f"/api/v1/episodes/{episode_id}/guests",
        json={
            "guests": [
                {"member_company_id": str(ACTIVE_MEMBER), "guest_display_name": "虚构嘉宾甲", "role": "host"},
                {"guest_display_name": "虚构嘉宾丙", "authorization_id": str(SIGNED_LETTER), "role": "onstage"},
            ]
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert [guest["role"] for guest in body["guests"]] == ["host", "onstage"]
    assert body["guests"][1]["member_company_id"] is None
    assert _count(api, EpisodeGuest, episode_id) == 2

    refused = api.client.post(
        f"/api/v1/episodes/{episode_id}/guests",
        json={"guests": [{"guest_display_name": "虚构嘉宾丁"}]},
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"][0]["code"] == "GUEST_AUTHORIZATION_REQUIRED"
    assert _count(api, EpisodeGuest, episode_id) == 2


def test_unknown_episode_is_404_on_every_endpoint(api: ApiHarness) -> None:
    missing = uuid.uuid4()
    chapters = api.client.post(f"/api/v1/episodes/{missing}/chapters", json={"chapters": [{"start_sec": 0, "title": "开场"}]})
    guests = api.client.post(f"/api/v1/episodes/{missing}/guests", json={"guests": [{"guest_display_name": "虚构嘉宾"}]})
    items = api.client.post(
        f"/api/v1/episodes/{missing}/related-items",
        json={"items": [{"item_type": "event", "item_id": str(uuid.uuid4())}]},
    )
    read = api.client.get(f"/api/v1/episodes/{missing}/related-items")
    assert [response.status_code for response in (chapters, guests, items, read)] == [404, 404, 404, 404]
    assert {response.json()["detail"]["code"] for response in (chapters, guests, items, read)} == {"EPISODE_NOT_FOUND"}
