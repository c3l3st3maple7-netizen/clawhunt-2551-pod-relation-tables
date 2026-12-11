from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.chapters import (
    ChapterValidationError,
    RelatedItemDuplicate,
    RelatedItemError,
    RelatedItemsLimit,
    replace_chapters,
    save_related_items,
    validate_chapters,
)
from app.models import EpisodeChapter, EpisodeGuest, EpisodeRelatedItem, PodcastEpisode

ORG = uuid.UUID("00000000-0000-0000-0000-0000000e0001")


def _episode(session: Session, duration_sec: int = 1800) -> PodcastEpisode:
    episode = PodcastEpisode(org_id=ORG, title="虚构节目", duration_sec=duration_sec)
    session.add(episode)
    session.flush()
    return episode


def test_valid_chapters_have_no_errors() -> None:
    chapters = [
        {"start_sec": 0, "title": "开场"},
        {"start_sec": 300, "title": "第一部分"},
        {"start_sec": 900, "title": "第二部分"},
    ]
    assert validate_chapters(chapters, 1800) == []


def test_first_chapter_not_zero() -> None:
    errors = validate_chapters([{"start_sec": 60, "title": "开场"}, {"start_sec": 300, "title": "中段"}], 1800)
    codes = [error.code for error in errors]
    assert "FIRST_NOT_ZERO" in codes
    assert errors[0].row == 1


def test_descending_time_is_reported() -> None:
    chapters = [{"start_sec": 0, "title": "开场"}, {"start_sec": 600, "title": "后段"}, {"start_sec": 300, "title": "倒序"}]
    errors = validate_chapters(chapters, 1800)
    assert any(error.code == "NOT_ASCENDING" and error.row == 3 for error in errors)


def test_duplicate_time_is_reported() -> None:
    chapters = [{"start_sec": 0, "title": "开场"}, {"start_sec": 300, "title": "甲"}, {"start_sec": 300, "title": "乙"}]
    errors = validate_chapters(chapters, 1800)
    assert any(error.code == "DUPLICATE_START" and error.row == 3 for error in errors)


def test_chapter_beyond_duration_is_reported() -> None:
    chapters = [{"start_sec": 0, "title": "开场"}, {"start_sec": 1800, "title": "超出"}]
    errors = validate_chapters(chapters, 1800)
    assert any(error.code == "EXCEEDS_DURATION" and error.row == 2 for error in errors)


def test_four_error_classes_are_all_covered() -> None:
    chapters = [
        {"start_sec": 30, "title": "开场"},
        {"start_sec": 600, "title": "甲"},
        {"start_sec": 600, "title": "乙"},
        {"start_sec": 2000, "title": "超出"},
    ]
    codes = {error.code for error in validate_chapters(chapters, 1800)}
    assert {"FIRST_NOT_ZERO", "NOT_ASCENDING", "DUPLICATE_START", "EXCEEDS_DURATION"} <= codes


def test_seventh_related_item_is_rejected(session: Session) -> None:
    episode = _episode(session)
    items = [{"item_type": "event", "item_id": uuid.uuid4(), "sort_order": i} for i in range(6)]
    save_related_items(session, ORG, episode.id, items)
    with pytest.raises(RelatedItemsLimit) as excinfo:
        save_related_items(session, ORG, episode.id, [{"item_type": "course", "item_id": uuid.uuid4(), "sort_order": 7}])
    assert excinfo.value.count == 7


def test_six_items_in_two_batches_are_allowed(session: Session) -> None:
    episode = _episode(session)
    first = [{"item_type": "event", "item_id": uuid.uuid4(), "sort_order": i} for i in range(3)]
    second = [{"item_type": "course", "item_id": uuid.uuid4(), "sort_order": i + 3} for i in range(3)]
    save_related_items(session, ORG, episode.id, first)
    save_related_items(session, ORG, episode.id, second)
    stored = session.query(EpisodeRelatedItem).filter_by(episode_id=episode.id).count()
    assert stored == 6


def test_guest_role_enum_is_enforced(session: Session) -> None:
    episode = _episode(session)
    session.add(EpisodeGuest(org_id=ORG, episode_id=episode.id, guest_display_name="虚构嘉宾", role="guest"))
    session.flush()
    with pytest.raises(IntegrityError):
        session.add(EpisodeGuest(org_id=ORG, episode_id=episode.id, guest_display_name="虚构嘉宾2", role="owner"))
        session.flush()
    session.rollback()


def test_guest_keeps_only_external_member_company_id(session: Session) -> None:
    episode = _episode(session)
    member_company_id = uuid.uuid4()
    guest = EpisodeGuest(
        org_id=ORG,
        episode_id=episode.id,
        guest_display_name="虚构嘉宾",
        member_company_id=member_company_id,
        role="onstage",
    )
    session.add(guest)
    session.flush()
    assert guest.member_company_id == member_company_id
    assert not hasattr(guest, "member_company_name")


def test_related_item_with_unknown_key_is_rejected(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(RelatedItemError) as excinfo:
        save_related_items(
            session, ORG, episode.id, [{"item_type": "event", "item_id": uuid.uuid4(), "sort_order": 1, "name": "x"}]
        )
    assert "unexpected key" in str(excinfo.value)


def test_related_item_type_is_validated_before_insert(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(RelatedItemError) as excinfo:
        save_related_items(session, ORG, episode.id, [{"item_type": "webinar", "item_id": uuid.uuid4(), "sort_order": 0}])
    assert "item_type" in str(excinfo.value)


def test_duplicate_target_inside_one_batch_is_rejected_before_insert(session: Session) -> None:
    episode = _episode(session)
    target = uuid.uuid4()
    batch = [
        {"item_type": "event", "item_id": target, "sort_order": 0},
        {"item_type": "event", "item_id": target, "sort_order": 1},
    ]
    with pytest.raises(RelatedItemDuplicate) as excinfo:
        save_related_items(session, ORG, episode.id, batch)
    assert excinfo.value.row == 2
    assert session.query(EpisodeRelatedItem).filter_by(episode_id=episode.id).count() == 0


def test_duplicate_of_a_stored_target_is_rejected(session: Session) -> None:
    episode = _episode(session)
    target = uuid.uuid4()
    save_related_items(session, ORG, episode.id, [{"item_type": "course", "item_id": target, "sort_order": 0}])
    with pytest.raises(RelatedItemDuplicate):
        save_related_items(session, ORG, episode.id, [{"item_type": "course", "item_id": target, "sort_order": 1}])
    assert session.query(EpisodeRelatedItem).filter_by(episode_id=episode.id).count() == 1


def test_replace_chapters_validates_against_the_stored_duration(session: Session) -> None:
    episode = _episode(session, duration_sec=600)
    replace_chapters(session, ORG, episode.id, [{"start_sec": 0, "title": "开场"}])
    with pytest.raises(ChapterValidationError) as excinfo:
        replace_chapters(
            session,
            ORG,
            episode.id,
            [{"start_sec": 0, "title": "开场"}, {"start_sec": 600, "title": "超出"}],
        )
    codes = {error.code for error in excinfo.value.errors}
    assert "EXCEEDS_DURATION" in codes
    live = session.query(EpisodeChapter).filter_by(episode_id=episode.id, deleted_at=None).all()
    assert [chapter.title for chapter in live] == ["开场"]


def test_replace_chapters_swaps_rows_and_keeps_sort_order(session: Session) -> None:
    episode = _episode(session, duration_sec=1800)
    replace_chapters(session, ORG, episode.id, [{"start_sec": 0, "title": "开场"}])
    rows = replace_chapters(
        session,
        ORG,
        episode.id,
        [
            {"start_sec": 0, "title": "开场", "summary": "简介"},
            {"start_sec": 300, "title": "第一部分"},
        ],
    )
    assert [row.sort_order for row in rows] == [0, 1]
    live = session.query(EpisodeChapter).filter_by(episode_id=episode.id, deleted_at=None).all()
    assert sorted(chapter.start_sec for chapter in live) == [0, 300]
    all_rows = session.query(EpisodeChapter).filter_by(episode_id=episode.id).count()
    assert all_rows == 3  # the replaced row is soft-deleted, not lost


def test_replace_chapters_on_unknown_episode_raises_lookup_error(session: Session) -> None:
    with pytest.raises(LookupError):
        replace_chapters(session, ORG, uuid.uuid4(), [{"start_sec": 0, "title": "开场"}])


def test_soft_deleted_related_item_can_be_restored_as_new_row(session: Session) -> None:
    from datetime import UTC, datetime

    episode = _episode(session)
    item_id = uuid.uuid4()
    first = save_related_items(session, ORG, episode.id, [{"item_type": "course", "item_id": item_id, "sort_order": 0}])
    first[0].deleted_at = datetime.now(tz=UTC)
    session.flush()
    second = save_related_items(session, ORG, episode.id, [{"item_type": "course", "item_id": item_id, "sort_order": 1}])
    assert second[0].id != first[0].id


def test_unknown_episode_raises_lookup_error(session: Session) -> None:
    with pytest.raises(LookupError):
        save_related_items(session, ORG, uuid.uuid4(), [])
