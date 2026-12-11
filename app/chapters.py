"""Chapter validation, chapter replacement and the related-item ceiling (S6-POD-002)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .models import ITEM_TYPES, EpisodeChapter, EpisodeRelatedItem, PodcastEpisode

MAX_RELATED_ITEMS = 6
CHAPTER_TITLE_MAX = 30
CHAPTER_KEYS = {"start_sec", "title", "summary"}
RELATED_ITEM_KEYS = {"item_type", "item_id", "sort_order"}


@dataclass(frozen=True)
class ChapterError:
    code: str
    row: int
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "row": self.row, "message": self.message}


class ChapterValidationError(Exception):
    """Raised with every problem in a chapter list; the caller answers 422 and writes nothing."""

    def __init__(self, errors: list[ChapterError]) -> None:
        super().__init__("; ".join(f"{error.code}@{error.row}" for error in errors))
        self.errors = errors


class RelatedItemError(Exception):
    """Base for the related-item rules that the service layer refuses."""

    code = "RELATED_ITEM_INVALID"

    def __init__(self, row: int, message: str) -> None:
        super().__init__(message)
        self.row = row
        self.message = message


class RelatedItemsLimit(RelatedItemError):
    """Raised when one episode would carry more than six related items."""

    code = "RELATED_ITEMS_LIMIT"

    def __init__(self, total: int, limit: int = MAX_RELATED_ITEMS) -> None:
        super().__init__(0, f"related items for one episode: {total} > {limit}")
        self.count = total
        self.limit = limit

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "row": self.row, "message": self.message, "count": self.count, "limit": self.limit}


class RelatedItemDuplicate(RelatedItemError):
    code = "DUPLICATE_RELATED_ITEM"


def validate_chapters(chapters: list[dict[str, Any]], duration_sec: int | None) -> list[ChapterError]:
    """Return every problem in the chapter list; an empty list means the chapters are valid.

    Row numbers are 1-based positions in the input list.
    """
    errors: list[ChapterError] = []
    if not chapters:
        return [ChapterError("EMPTY_CHAPTERS", 0, "至少需要一章")]

    seen: dict[int, int] = {}
    for index, chapter in enumerate(chapters, 1):
        unknown = set(chapter) - CHAPTER_KEYS
        if unknown:
            errors.append(ChapterError("CHAPTER_FIELD_UNKNOWN", index, f"不支持的字段 {sorted(unknown)}"))
        start = chapter.get("start_sec")
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            errors.append(ChapterError("INVALID_START", index, "start_sec 必须是 ≥0 的整数"))
            continue
        if start in seen:
            errors.append(
                ChapterError("DUPLICATE_START", index, f"start_sec={start} 与第 {seen[start]} 章重复")
            )
        else:
            seen[start] = index

    first = chapters[0].get("start_sec")
    if first != 0:
        errors.append(ChapterError("FIRST_NOT_ZERO", 1, f"第一章必须从 0 开始，实际 {first}"))

    for index in range(1, len(chapters)):
        previous = chapters[index - 1].get("start_sec")
        current = chapters[index].get("start_sec")
        if isinstance(previous, int) and isinstance(current, int) and current <= previous:
            errors.append(
                ChapterError("NOT_ASCENDING", index + 1, f"start_sec 必须严格递增：{previous} → {current}")
            )

    starts = [(index, c["start_sec"]) for index, c in enumerate(chapters, 1) if isinstance(c.get("start_sec"), int)]
    if duration_sec is not None and starts:
        last_index, last_start = max(starts, key=lambda pair: (pair[1], -pair[0]))
        if last_start >= duration_sec:
            errors.append(
                ChapterError("EXCEEDS_DURATION", last_index, f"最后一章 {last_start}s 不小于节目时长 {duration_sec}s")
            )

    for index, chapter in enumerate(chapters, 1):
        title = chapter.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(ChapterError("TITLE_MISSING", index, "章节标题不能为空"))
        elif len(title) > CHAPTER_TITLE_MAX:
            errors.append(ChapterError("TITLE_TOO_LONG", index, f"标题 {len(title)} 字 > {CHAPTER_TITLE_MAX}"))
    return errors


def replace_chapters(
    session: Session, org_id: uuid.UUID, episode_id: uuid.UUID, chapters: list[dict[str, Any]]
) -> list[EpisodeChapter]:
    """Validate against the stored episode duration, then swap the chapter rows in one transaction.

    The old rows are soft-deleted and the new ones inserted inside the caller's transaction: a
    rejected list leaves the previous chapters untouched, and the partial unique index on
    ``(episode_id, start_sec)`` never sees the old and the new row at the same time.
    """
    episode = session.execute(
        select(PodcastEpisode.duration_sec).where(PodcastEpisode.id == episode_id).with_for_update()
    ).first()
    if episode is None:
        raise LookupError(f"episode {episode_id} not found")

    errors = validate_chapters(chapters, episode[0])
    if errors:
        raise ChapterValidationError(errors)

    session.execute(
        update(EpisodeChapter)
        .where(EpisodeChapter.episode_id == episode_id, EpisodeChapter.deleted_at.is_(None))
        .values(deleted_at=func.now())
    )
    rows = [
        EpisodeChapter(
            org_id=org_id,
            episode_id=episode_id,
            start_sec=chapter["start_sec"],
            title=str(chapter["title"]),
            summary=chapter.get("summary"),
            sort_order=index,
        )
        for index, chapter in enumerate(chapters)
    ]
    session.add_all(rows)
    session.flush()
    return rows


def _as_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str):
        try:
            return uuid.UUID(value)
        except ValueError:
            return None
    return None


def save_related_items(
    session: Session, org_id: uuid.UUID, episode_id: uuid.UUID, items: list[dict[str, Any]]
) -> list[EpisodeRelatedItem]:
    """Persist related items, enforcing the six-item ceiling per episode.

    The episode row is locked first (``SELECT ... FOR UPDATE``), so two workers saving at the same
    time cannot each count five rows and both add two: the second waits, then sees the first batch.
    Duplicates are refused before the insert, so a rejected batch never writes a partial set.
    """
    episode = session.execute(
        select(PodcastEpisode.id).where(PodcastEpisode.id == episode_id).with_for_update()
    ).first()
    if episode is None:
        raise LookupError(f"episode {episode_id} not found")

    targets: list[tuple[str, uuid.UUID]] = []
    for index, item in enumerate(items, 1):
        unknown = set(item) - RELATED_ITEM_KEYS
        if unknown:
            raise RelatedItemError(index, f"unexpected key(s) {sorted(unknown)}")
        item_type = item.get("item_type")
        if item_type not in ITEM_TYPES:
            raise RelatedItemError(index, f"item_type {item_type!r} not in {ITEM_TYPES}")
        item_id = _as_uuid(item.get("item_id"))
        if item_id is None:
            raise RelatedItemError(index, f"item_id {item.get('item_id')!r} is not a UUID")
        targets.append((item_type, item_id))

    stored = {
        (row.item_type, row.item_id)
        for row in session.execute(
            select(EpisodeRelatedItem).where(
                EpisodeRelatedItem.episode_id == episode_id,
                EpisodeRelatedItem.deleted_at.is_(None),
            )
        ).scalars()
    }
    seen: dict[tuple[str, uuid.UUID], int] = {}
    for index, target in enumerate(targets, 1):
        if target in stored:
            raise RelatedItemDuplicate(index, f"{target[0]}:{target[1]} 已关联到该节目")
        if target in seen:
            raise RelatedItemDuplicate(index, f"与第 {seen[target]} 行重复：{target[0]}:{target[1]}")
        seen[target] = index

    total = len(stored) + len(items)
    if total > MAX_RELATED_ITEMS:
        raise RelatedItemsLimit(total)

    rows = [
        EpisodeRelatedItem(
            org_id=org_id,
            episode_id=episode_id,
            item_type=item_type,
            item_id=item_id,
            sort_order=int(item.get("sort_order", index - 1)),
        )
        for index, (item, (item_type, item_id)) in enumerate(zip(items, targets, strict=True))
    ]
    session.add_all(rows)
    session.flush()
    return rows
