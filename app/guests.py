"""Guest rows and their authorization rules (S6-POD-002).

Two kinds of guest appear on an episode:

* a member-company guest — ``member_company_id`` points at a member company in S2-CRM;
* a non-member guest — ``member_company_id`` is null and a signed authorization letter
  (``authorization_id``) is required, because nothing else authorises the appearance.

Both kinds may carry an authorization letter; when they do, it must exist and be signed.
Every rule is collected per row (1-based) before anything is written, so a rejected payload
writes nothing at all.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import GUEST_ROLES, EpisodeGuest, PodcastEpisode
from .stubs import (
    MEMBER_ACTIVE,
    AuthorizationRegistry,
    InMemoryAuthorizations,
    InMemoryMemberCompanies,
    MemberCompanyDirectory,
)

GUEST_NAME_MAX = 60
GUEST_TITLE_MAX = 80
GUEST_KEYS = {"member_company_id", "guest_display_name", "guest_title", "role", "sort_order", "authorization_id"}
AUTHORIZATION_SIGNED = "signed"


@dataclass(frozen=True)
class GuestRuleError:
    code: str
    row: int
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "row": self.row, "message": self.message}


class GuestValidationError(Exception):
    """Raised with every problem found; the caller rolls back and answers 422."""

    def __init__(self, errors: list[GuestRuleError]) -> None:
        super().__init__("; ".join(f"{error.code}@{error.row}" for error in errors))
        self.errors = errors


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    if value is None or isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def validate_guests(
    guests: list[dict[str, Any]],
    directory: MemberCompanyDirectory | None = None,
    authorizations: AuthorizationRegistry | None = None,
    taken_member_ids: set[uuid.UUID] | None = None,
) -> list[GuestRuleError]:
    """Return every rule violation for the payload; an empty list means it may be saved."""
    directory = directory or InMemoryMemberCompanies()
    authorizations = authorizations or InMemoryAuthorizations()
    stored = taken_member_ids or set()
    seen: dict[uuid.UUID, int] = {}
    errors: list[GuestRuleError] = []

    if not guests:
        return [GuestRuleError("EMPTY_GUESTS", 0, "至少需要一位嘉宾")]

    for index, guest in enumerate(guests, 1):
        unknown = set(guest) - GUEST_KEYS
        if unknown:
            errors.append(GuestRuleError("GUEST_FIELD_UNKNOWN", index, f"不支持的字段 {sorted(unknown)}"))

        name = guest.get("guest_display_name")
        if not isinstance(name, str) or not name.strip():
            errors.append(GuestRuleError("GUEST_NAME_REQUIRED", index, "guest_display_name 不能为空"))
        elif len(name) > GUEST_NAME_MAX:
            errors.append(GuestRuleError("GUEST_NAME_TOO_LONG", index, f"{len(name)} 字 > {GUEST_NAME_MAX}"))

        title = guest.get("guest_title")
        if title is not None and (not isinstance(title, str) or len(title) > GUEST_TITLE_MAX):
            errors.append(GuestRuleError("GUEST_TITLE_TOO_LONG", index, f"guest_title 不得超过 {GUEST_TITLE_MAX} 字"))

        role = guest.get("role", "guest")
        if role not in GUEST_ROLES:
            errors.append(GuestRuleError("GUEST_ROLE_INVALID", index, f"role {role!r} 不在 {GUEST_ROLES}"))

        raw_member = guest.get("member_company_id")
        member_id = _uuid_or_none(raw_member)
        if raw_member is not None and member_id is None:
            errors.append(GuestRuleError("MEMBER_COMPANY_ID_INVALID", index, f"{raw_member!r} 不是 UUID"))
        if member_id is not None:
            company = directory.get(member_id)
            if company is None:
                errors.append(
                    GuestRuleError("MEMBER_COMPANY_UNKNOWN", index, f"会员企业 {member_id} 不存在")
                )
            elif company.status != MEMBER_ACTIVE:
                errors.append(
                    GuestRuleError(
                        "MEMBER_COMPANY_INACTIVE", index, f"会员企业状态 {company.status}，不可作为嘉宾来源"
                    )
                )
            if member_id in stored:
                errors.append(GuestRuleError("DUPLICATE_GUEST", index, "该会员企业已在节目嘉宾中"))
            elif member_id in seen:
                errors.append(
                    GuestRuleError("DUPLICATE_GUEST", index, f"与第 {seen[member_id]} 行是同一家会员企业")
                )
            else:
                seen[member_id] = index

        raw_authorization = guest.get("authorization_id")
        authorization_id = _uuid_or_none(raw_authorization)
        if raw_authorization is not None and authorization_id is None:
            errors.append(
                GuestRuleError("AUTHORIZATION_ID_INVALID", index, f"{raw_authorization!r} 不是 UUID")
            )
        if member_id is None and authorization_id is None:
            errors.append(
                GuestRuleError(
                    "GUEST_AUTHORIZATION_REQUIRED",
                    index,
                    "非会员嘉宾必须提供授权书 authorization_id",
                )
            )
        if authorization_id is not None:
            letter = authorizations.get(authorization_id)
            if letter is None:
                errors.append(
                    GuestRuleError("AUTHORIZATION_UNKNOWN", index, f"授权书 {authorization_id} 不存在")
                )
            elif letter.status != AUTHORIZATION_SIGNED:
                errors.append(
                    GuestRuleError("AUTHORIZATION_REVOKED", index, f"授权书状态 {letter.status}，不可用")
                )
    return errors


def add_guests(
    session: Session,
    org_id: uuid.UUID,
    episode_id: uuid.UUID,
    guests: list[dict[str, Any]],
    directory: MemberCompanyDirectory | None = None,
    authorizations: AuthorizationRegistry | None = None,
) -> list[EpisodeGuest]:
    """Insert guest rows, refusing the whole payload when any row breaks a rule."""
    episode = session.execute(select(PodcastEpisode.id).where(PodcastEpisode.id == episode_id)).first()
    if episode is None:
        raise LookupError(f"episode {episode_id} not found")

    member_ids = session.execute(
        select(EpisodeGuest.member_company_id).where(
            EpisodeGuest.episode_id == episode_id,
            EpisodeGuest.deleted_at.is_(None),
            EpisodeGuest.member_company_id.is_not(None),
        )
    ).scalars()
    stored = {member_id for member_id in member_ids if member_id is not None}
    errors = validate_guests(guests, directory, authorizations, stored)
    if errors:
        raise GuestValidationError(errors)

    rows: list[EpisodeGuest] = []
    for index, guest in enumerate(guests, 1):
        raw_sort = guest.get("sort_order")
        rows.append(
            EpisodeGuest(
                org_id=org_id,
                episode_id=episode_id,
                member_company_id=_uuid_or_none(guest.get("member_company_id")),
                guest_display_name=str(guest["guest_display_name"]).strip(),
                guest_title=guest.get("guest_title"),
                role=guest.get("role", "guest"),
                sort_order=int(raw_sort) if raw_sort is not None else index,
                authorization_id=_uuid_or_none(guest.get("authorization_id")),
            )
        )
    session.add_all(rows)
    session.flush()
    return rows
