"""HTTP surface for the three relation tables (S6-POD-002).

Every rejection is answered as 422 with a machine-readable ``detail`` and leaves the database
exactly as it was: the endpoint rolls the transaction back before it answers.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from .chapters import (
    MAX_RELATED_ITEMS,
    ChapterValidationError,
    RelatedItemDuplicate,
    RelatedItemError,
    RelatedItemsLimit,
    replace_chapters,
    save_related_items,
)
from .guests import GuestValidationError, add_guests
from .models import EpisodeGuest, EpisodeRelatedItem, PodcastEpisode
from .stubs import (
    AuthorizationRegistry,
    ContentCatalog,
    InMemoryAuthorizations,
    InMemoryContentCatalog,
    InMemoryMemberCompanies,
    MemberCompanyDirectory,
)


class ChapterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_sec: int
    title: str
    summary: str | None = None


class ChaptersIn(BaseModel):
    chapters: list[ChapterIn]


class GuestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    member_company_id: uuid.UUID | None = None
    guest_display_name: str
    guest_title: str | None = None
    role: str = "guest"
    sort_order: int | None = None
    authorization_id: uuid.UUID | None = None


class GuestsIn(BaseModel):
    guests: list[GuestIn]


class RelatedItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_type: str
    item_id: uuid.UUID
    sort_order: int = 0


class RelatedItemsIn(BaseModel):
    items: list[RelatedItemIn]


UNPROCESSABLE = 422


def _session_dependency(request: Request) -> Iterator[Session]:
    factory: Callable[[], Session] = request.app.state.session_factory
    session = factory()
    try:
        yield session
    finally:
        session.close()


def _fail(session: Session, status_code: int, detail: dict[str, Any]) -> None:
    session.rollback()
    raise HTTPException(status_code=status_code, detail=detail)


def create_app(
    session_factory: Callable[[], Session] | None = None,
    directory: MemberCompanyDirectory | None = None,
    authorizations: AuthorizationRegistry | None = None,
    catalog: ContentCatalog | None = None,
) -> FastAPI:
    app = FastAPI(title="podcast relation tables (S6-POD-002)", version="1.0.0")
    if session_factory is None:
        from .db import build_engine, build_session_factory

        session_factory = build_session_factory(build_engine())
    app.state.session_factory = session_factory
    app.state.directory = directory or InMemoryMemberCompanies()
    app.state.authorizations = authorizations or InMemoryAuthorizations()
    app.state.catalog = catalog or InMemoryContentCatalog()

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/episodes/{episode_id}/chapters")
    def put_chapters(
        episode_id: uuid.UUID,
        payload: ChaptersIn,
        request: Request,
        session: Session = Depends(_session_dependency),
    ) -> dict[str, Any]:
        rows = [chapter.model_dump() for chapter in payload.chapters]
        try:
            saved = replace_chapters(
                session, _org_of(request, episode_id), episode_id, rows
            )
            session.commit()
        except LookupError:
            _fail(session, status.HTTP_404_NOT_FOUND, {"code": "EPISODE_NOT_FOUND"})
        except ChapterValidationError as error:
            _fail(
                session,
                UNPROCESSABLE,
                {"code": "CHAPTER_VALIDATION_FAILED", "errors": [item.as_dict() for item in error.errors]},
            )
        return {
            "episode_id": str(episode_id),
            "chapters": [
                {
                    "id": str(row.id),
                    "start_sec": row.start_sec,
                    "title": row.title,
                    "summary": row.summary,
                    "sort_order": row.sort_order,
                }
                for row in saved
            ],
        }

    @app.post("/api/v1/episodes/{episode_id}/guests", status_code=status.HTTP_201_CREATED)
    def post_guests(
        episode_id: uuid.UUID,
        payload: GuestsIn,
        request: Request,
        session: Session = Depends(_session_dependency),
    ) -> dict[str, Any]:
        guests = [guest.model_dump() for guest in payload.guests]
        try:
            saved = add_guests(
                session,
                _org_of(request, episode_id),
                episode_id,
                guests,
                directory=request.app.state.directory,
                authorizations=request.app.state.authorizations,
            )
            session.commit()
        except LookupError:
            _fail(session, status.HTTP_404_NOT_FOUND, {"code": "EPISODE_NOT_FOUND"})
        except GuestValidationError as error:
            _fail(
                session,
                UNPROCESSABLE,
                {"code": "GUEST_VALIDATION_FAILED", "errors": [item.as_dict() for item in error.errors]},
            )
        return {
            "episode_id": str(episode_id),
            "guests": [_guest_json(row) for row in saved],
        }

    @app.post("/api/v1/episodes/{episode_id}/related-items", status_code=status.HTTP_201_CREATED)
    def post_related_items(
        episode_id: uuid.UUID,
        payload: RelatedItemsIn,
        request: Request,
        session: Session = Depends(_session_dependency),
    ) -> dict[str, Any]:
        items = [item.model_dump() for item in payload.items]
        try:
            saved = save_related_items(session, _org_of(request, episode_id), episode_id, items)
            session.commit()
        except LookupError:
            _fail(session, status.HTTP_404_NOT_FOUND, {"code": "EPISODE_NOT_FOUND"})
        except RelatedItemsLimit as error:
            _fail(session, UNPROCESSABLE, error.as_dict())
        except RelatedItemDuplicate as error:
            _fail(
                session,
                UNPROCESSABLE,
                {"code": error.code, "row": error.row, "message": error.message},
            )
        except RelatedItemError as error:
            _fail(
                session,
                UNPROCESSABLE,
                {"code": error.code, "row": error.row, "message": error.message},
            )
        return {
            "episode_id": str(episode_id),
            "saved": len(saved),
            "items": [
                {"item_type": row.item_type, "item_id": str(row.item_id), "sort_order": row.sort_order}
                for row in saved
            ],
        }

    @app.get("/api/v1/episodes/{episode_id}/related-items")
    def get_related_items(
        episode_id: uuid.UUID,
        request: Request,
        session: Session = Depends(_session_dependency),
    ) -> dict[str, Any]:
        if session.execute(select(PodcastEpisode.id).where(PodcastEpisode.id == episode_id)).first() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "EPISODE_NOT_FOUND"})
        rows = list(
            session.execute(
                select(EpisodeRelatedItem)
                .where(
                    EpisodeRelatedItem.episode_id == episode_id,
                    EpisodeRelatedItem.deleted_at.is_(None),
                )
                .order_by(EpisodeRelatedItem.sort_order, EpisodeRelatedItem.created_at)
            ).scalars()
        )
        catalog: ContentCatalog = request.app.state.catalog
        return {
            "episode_id": str(episode_id),
            "limit": MAX_RELATED_ITEMS,
            "items": [
                {
                    "item_type": row.item_type,
                    "item_id": str(row.item_id),
                    "sort_order": row.sort_order,
                    "title": catalog.title(row.item_type, row.item_id),
                    "resolved": catalog.title(row.item_type, row.item_id) is not None,
                }
                for row in rows
            ],
        }

    return app


def _org_of(request: Request, episode_id: uuid.UUID) -> uuid.UUID:
    """The PoC has no auth layer; a real deployment takes the org from the access token."""
    return getattr(request.state, "org_id", None) or uuid.uuid5(uuid.NAMESPACE_URL, f"org:{episode_id}")


def _guest_json(row: EpisodeGuest) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "guest_display_name": row.guest_display_name,
        "guest_title": row.guest_title,
        "role": row.role,
        "member_company_id": str(row.member_company_id) if row.member_company_id else None,
        "authorization_id": str(row.authorization_id) if row.authorization_id else None,
        "sort_order": row.sort_order,
    }
