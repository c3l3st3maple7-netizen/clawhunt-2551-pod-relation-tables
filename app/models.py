"""Episode chapters, guests and related items (S6-POD-002).

``podcast_episodes`` belongs to S6-POD-001; this PoC ships a minimal stand-in so the three relation
tables and their foreign keys can be migrated and tested on their own (README documents the joint).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

GUEST_ROLES = ("guest", "host", "onstage")
ITEM_TYPES = ("event", "course", "opportunity")


class Base(DeclarativeBase):
    pass


class OrgScoped:
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PodcastEpisode(OrgScoped, Base):
    """Minimal stand-in for S6-POD-001's episode master table."""

    __tablename__ = "podcast_episodes"

    title: Mapped[str] = mapped_column(String(60), nullable=False)
    duration_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")


class EpisodeChapter(OrgScoped, Base):
    __tablename__ = "episode_chapters"
    __table_args__ = (
        Index(
            "uq_episode_chapters_episode_start",
            "episode_id",
            "start_sec",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        CheckConstraint("start_sec >= 0", name="ck_episode_chapters_start"),
        CheckConstraint("char_length(title) <= 30", name="ck_episode_chapters_title_len"),
        Index("ix_episode_chapters_episode_sort", "episode_id", "sort_order"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("podcast_episodes.id", ondelete="CASCADE"), nullable=False
    )
    start_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(30), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class EpisodeGuest(OrgScoped, Base):
    __tablename__ = "episode_guests"
    __table_args__ = (
        CheckConstraint("role IN ('guest','host','onstage')", name="ck_episode_guests_role"),
        Index(
            "uq_episode_guests_episode_member",
            "episode_id",
            "member_company_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND member_company_id IS NOT NULL"),
        ),
        Index("ix_episode_guests_episode", "episode_id", "sort_order"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("podcast_episodes.id", ondelete="CASCADE"), nullable=False
    )
    member_company_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    guest_display_name: Mapped[str] = mapped_column(String(60), nullable=False)
    guest_title: Mapped[str | None] = mapped_column(String(80), nullable=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="guest")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    authorization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class EpisodeRelatedItem(OrgScoped, Base):
    __tablename__ = "episode_related_items"
    __table_args__ = (
        CheckConstraint("item_type IN ('event','course','opportunity')", name="ck_episode_related_items_type"),
        Index(
            "uq_episode_related_items_target",
            "episode_id",
            "item_type",
            "item_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_episode_related_items_episode", "episode_id", "sort_order"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("podcast_episodes.id", ondelete="CASCADE"), nullable=False
    )
    item_type: Mapped[str] = mapped_column(String(20), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
