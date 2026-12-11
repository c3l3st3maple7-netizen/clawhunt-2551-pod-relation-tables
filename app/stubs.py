"""Interface stubs for data owned by other tickets (S2-CRM and the content modules).

This ticket stores external IDs only. Everything behind those IDs is read through the small
protocols below, so the real clients can replace the in-memory doubles without touching the
models, the migration, or the validation rules. The joints are listed in README section 5.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

MEMBER_ACTIVE = "active"


@dataclass(frozen=True)
class MemberCompany:
    """One row of S2-CRM's member-company directory, reduced to what this ticket reads."""

    id: uuid.UUID
    display_name: str
    status: str  # active | suspended | resigned


@dataclass(frozen=True)
class AuthorizationLetter:
    """One signed authorization letter (授权书) held by the authorization module."""

    id: uuid.UUID
    subject_name: str
    status: str  # signed | revoked


class MemberCompanyDirectory(Protocol):
    def get(self, member_company_id: uuid.UUID) -> MemberCompany | None: ...


class AuthorizationRegistry(Protocol):
    def get(self, authorization_id: uuid.UUID) -> AuthorizationLetter | None: ...


class ContentCatalog(Protocol):
    """Events, courses and public opportunities (招商/活动/课程 modules)."""

    def title(self, item_type: str, item_id: uuid.UUID) -> str | None: ...


class InMemoryMemberCompanies:
    def __init__(self, rows: list[MemberCompany] | None = None) -> None:
        self._rows = {row.id: row for row in rows or []}

    def get(self, member_company_id: uuid.UUID) -> MemberCompany | None:
        return self._rows.get(member_company_id)

    def add(self, row: MemberCompany) -> None:
        self._rows[row.id] = row


class InMemoryAuthorizations:
    def __init__(self, rows: list[AuthorizationLetter] | None = None) -> None:
        self._rows = {row.id: row for row in rows or []}

    def get(self, authorization_id: uuid.UUID) -> AuthorizationLetter | None:
        return self._rows.get(authorization_id)

    def add(self, row: AuthorizationLetter) -> None:
        self._rows[row.id] = row


class InMemoryContentCatalog:
    def __init__(self, rows: dict[tuple[str, uuid.UUID], str] | None = None) -> None:
        self._rows = dict(rows or {})

    def title(self, item_type: str, item_id: uuid.UUID) -> str | None:
        return self._rows.get((item_type, item_id))

    def add(self, item_type: str, item_id: uuid.UUID, title: str) -> None:
        self._rows[(item_type, item_id)] = title
