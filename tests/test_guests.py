from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.guests import GuestValidationError, add_guests, validate_guests
from app.models import EpisodeGuest, PodcastEpisode
from tests.conftest import (
    ACTIVE_MEMBER,
    ORG,
    REVOKED_LETTER,
    SIGNED_LETTER,
    SUSPENDED_MEMBER,
    authorization_letters,
    member_companies,
)


def _episode(session: Session) -> PodcastEpisode:
    episode = PodcastEpisode(org_id=ORG, title="虚构节目", duration_sec=1800)
    session.add(episode)
    session.flush()
    return episode


def _codes(guests: list[dict[str, object]]) -> set[str]:
    return {error.code for error in validate_guests(guests, member_companies(), authorization_letters())}


def _rows(session: Session, episode_id: uuid.UUID) -> list[EpisodeGuest]:
    return list(session.execute(select(EpisodeGuest).where(EpisodeGuest.episode_id == episode_id)).scalars())


def test_member_guest_is_saved_with_the_external_id_only(session: Session) -> None:
    episode = _episode(session)
    guest = add_guests(
        session,
        ORG,
        episode.id,
        [{"member_company_id": ACTIVE_MEMBER, "guest_display_name": "虚构嘉宾甲", "guest_title": "总监", "role": "guest"}],
        member_companies(),
        authorization_letters(),
    )[0]
    assert guest.member_company_id == ACTIVE_MEMBER
    assert not hasattr(guest, "member_company_name")
    assert guest.role == "guest"


def test_member_guest_from_an_unknown_company_is_refused(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(GuestValidationError) as excinfo:
        add_guests(
            session,
            ORG,
            episode.id,
            [{"member_company_id": uuid.uuid4(), "guest_display_name": "虚构嘉宾"}],
            member_companies(),
            authorization_letters(),
        )
    assert {error.code for error in excinfo.value.errors} == {"MEMBER_COMPANY_UNKNOWN"}
    assert _rows(session, episode.id) == []


def test_member_guest_from_a_suspended_company_is_refused(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(GuestValidationError) as excinfo:
        add_guests(
            session,
            ORG,
            episode.id,
            [{"member_company_id": SUSPENDED_MEMBER, "guest_display_name": "虚构嘉宾"}],
            member_companies(),
            authorization_letters(),
        )
    assert {error.code for error in excinfo.value.errors} == {"MEMBER_COMPANY_INACTIVE"}


def test_non_member_guest_without_an_authorization_letter_is_refused(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(GuestValidationError) as excinfo:
        add_guests(
            session,
            ORG,
            episode.id,
            [{"guest_display_name": "虚构嘉宾丙", "member_company_id": None}],
            member_companies(),
            authorization_letters(),
        )
    assert {error.code for error in excinfo.value.errors} == {"GUEST_AUTHORIZATION_REQUIRED"}


def test_non_member_guest_with_a_signed_letter_is_saved(session: Session) -> None:
    episode = _episode(session)
    guest = add_guests(
        session,
        ORG,
        episode.id,
        [{"guest_display_name": "虚构嘉宾甲", "role": "onstage", "authorization_id": SIGNED_LETTER}],
        member_companies(),
        authorization_letters(),
    )[0]
    assert guest.member_company_id is None
    assert guest.authorization_id == SIGNED_LETTER
    assert guest.role == "onstage"


def test_a_revoked_letter_is_refused(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(GuestValidationError) as excinfo:
        add_guests(
            session,
            ORG,
            episode.id,
            [{"guest_display_name": "虚构嘉宾乙", "authorization_id": REVOKED_LETTER}],
            member_companies(),
            authorization_letters(),
        )
    assert {error.code for error in excinfo.value.errors} == {"AUTHORIZATION_REVOKED"}


def test_an_unknown_letter_is_refused_even_for_a_member_guest(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(GuestValidationError) as excinfo:
        add_guests(
            session,
            ORG,
            episode.id,
            [{"member_company_id": ACTIVE_MEMBER, "guest_display_name": "虚构嘉宾", "authorization_id": uuid.uuid4()}],
            member_companies(),
            authorization_letters(),
        )
    assert {error.code for error in excinfo.value.errors} == {"AUTHORIZATION_UNKNOWN"}


def test_invalid_role_and_blank_name_are_reported_per_row() -> None:
    codes = _codes([{"guest_display_name": "  ", "role": "owner", "authorization_id": SIGNED_LETTER}])
    assert {"GUEST_NAME_REQUIRED", "GUEST_ROLE_INVALID"} <= codes


def test_the_same_member_company_twice_in_one_payload_is_refused(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(GuestValidationError) as excinfo:
        add_guests(
            session,
            ORG,
            episode.id,
            [
                {"member_company_id": ACTIVE_MEMBER, "guest_display_name": "虚构嘉宾甲"},
                {"member_company_id": ACTIVE_MEMBER, "guest_display_name": "虚构嘉宾甲(重复)"},
            ],
            member_companies(),
            authorization_letters(),
        )
    assert [error.code for error in excinfo.value.errors] == ["DUPLICATE_GUEST"]
    assert excinfo.value.errors[0].row == 2


def test_a_member_company_already_on_the_episode_is_refused(session: Session) -> None:
    episode = _episode(session)
    add_guests(
        session,
        ORG,
        episode.id,
        [{"member_company_id": ACTIVE_MEMBER, "guest_display_name": "虚构嘉宾甲"}],
        member_companies(),
        authorization_letters(),
    )
    with pytest.raises(GuestValidationError) as excinfo:
        add_guests(
            session,
            ORG,
            episode.id,
            [{"member_company_id": ACTIVE_MEMBER, "guest_display_name": "虚构嘉宾甲"}],
            member_companies(),
            authorization_letters(),
        )
    assert {error.code for error in excinfo.value.errors} == {"DUPLICATE_GUEST"}


def test_one_bad_row_leaves_the_whole_batch_unwritten(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(GuestValidationError):
        add_guests(
            session,
            ORG,
            episode.id,
            [
                {"member_company_id": ACTIVE_MEMBER, "guest_display_name": "虚构嘉宾甲"},
                {"guest_display_name": "虚构嘉宾丙"},
            ],
            member_companies(),
            authorization_letters(),
        )
    assert _rows(session, episode.id) == []


def test_database_refuses_a_second_row_for_the_same_member_company(session: Session) -> None:
    episode = _episode(session)
    session.add(
        EpisodeGuest(org_id=ORG, episode_id=episode.id, member_company_id=ACTIVE_MEMBER, guest_display_name="虚构嘉宾甲")
    )
    session.flush()
    with pytest.raises(IntegrityError):
        session.add(
            EpisodeGuest(
                org_id=ORG, episode_id=episode.id, member_company_id=ACTIVE_MEMBER, guest_display_name="虚构嘉宾甲(重复)"
            )
        )
        session.flush()
    session.rollback()


def test_database_refuses_an_unknown_role_even_when_the_service_is_bypassed(session: Session) -> None:
    episode = _episode(session)
    with pytest.raises(IntegrityError):
        session.add(EpisodeGuest(org_id=ORG, episode_id=episode.id, guest_display_name="虚构嘉宾", role="owner"))
        session.flush()
    session.rollback()


def test_unknown_episode_raises_lookup_error(session: Session) -> None:
    with pytest.raises(LookupError):
        add_guests(session, ORG, uuid.uuid4(), [{"guest_display_name": "虚构嘉宾", "authorization_id": SIGNED_LETTER}])
