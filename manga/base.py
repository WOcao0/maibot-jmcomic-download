"""漫画源的统一数据模型与接口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from ..common import MangaError, PdfArtifact, parse_chapter_spec

R18_RATINGS = frozenset({"erotica", "pornographic"})
RATING_LABELS = {
    "safe": "全年龄",
    "suggestive": "暗示性",
    "erotica": "R18（erotica）",
    "pornographic": "R18（pornographic）",
    "unknown": "未分级",
}


@dataclass(frozen=True)
class SearchResult:
    source: str
    source_name: str
    id: str
    title: str
    author: str = ""
    tags: tuple[str, ...] = ()
    rating: str = "safe"
    url: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Chapter:
    id: str
    index: int | None
    title: str
    chapter: str = ""
    language: str = ""
    pages: int = 0


@dataclass(frozen=True)
class MangaDetail:
    source: str
    source_name: str
    id: str
    title: str
    author: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()
    rating: str = "safe"
    url: str = ""
    status: str = ""
    chapters: tuple[Chapter, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)


def rating_label(rating: str) -> str:
    return RATING_LABELS.get((rating or "unknown").lower(), str(rating or "未分级"))


class MangaSource(ABC):
    """一个漫画源：搜索、详情（含章节列表）、按章节下载成 PDF。"""

    source_id: str
    display_name: str

    @abstractmethod
    def search(
        self,
        keyword: str,
        page: int = 1,
        limit: int = 10,
        *,
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> list[SearchResult]:
        raise NotImplementedError

    @abstractmethod
    def detail(
        self,
        target: str,
        *,
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> MangaDetail:
        raise NotImplementedError

    @abstractmethod
    def download(
        self,
        target: str,
        chapters: str,
        workdir: Path,
        *,
        allow_r18: bool = False,
        include_suggestive: bool = False,
        max_chapters: int = 5,
        jpeg_quality: int = 70,
        encrypt_pdf: bool = True,
        password_length: int = 12,
        image_threads: int = 8,
        detail: MangaDetail | None = None,
    ) -> tuple[list[PdfArtifact], str]:
        raise NotImplementedError


def select_chapters(
    chapters: Sequence[Chapter],
    spec: str,
    max_chapters: int = 5,
) -> tuple[list[Chapter], str]:
    """按「第几话」表达式挑章节；超过上限时截取前 N 话并返回提示。"""
    all_chapters = list(chapters)
    if not all_chapters:
        return [], "该漫画没有可下载的章节。"

    wanted = parse_chapter_spec(spec)
    if wanted is None:
        selected = all_chapters
    else:
        index_map: dict[int, Chapter] = {}
        for chapter in all_chapters:
            if chapter.index is not None:
                index_map.setdefault(chapter.index, chapter)
        missing = [i for i in wanted if i not in index_map]
        if missing:
            raise MangaError(
                f"共 {len(all_chapters)} 话，找不到第 "
                + "、".join(str(i) for i in missing[:5])
                + " 话。"
            )
        selected = [index_map[i] for i in wanted]

    notice = ""
    if len(selected) > max_chapters:
        notice = (
            f"该漫画共 {len(selected)} 个待下载章节，单次最多 {max_chapters} 话，"
            f"已自动截取前 {max_chapters} 话。"
        )
        selected = selected[:max_chapters]
    return selected, notice


def format_manga_detail(detail: MangaDetail, chapter_limit: int = 60) -> str:
    sep = "─" * 42
    lines = [
        sep,
        f"  📖 标题:  {detail.title or '未知'}",
        f"  🆔 来源:  {detail.source_name} ({detail.source})",
        f"  🔗 ID:    {detail.id}",
    ]
    if detail.url:
        lines.append(f"  🌐 链接:  {detail.url}")
    lines.extend(
        [
            f"  ✍️ 作者:  {detail.author or '未知'}",
            f"  🔞 分级:  {rating_label(detail.rating)}",
        ]
    )
    if detail.status:
        lines.append(f"  📌 状态:  {detail.status}")
    lines.append(sep)
    if detail.tags:
        lines.append(f"  🏷️ 标签:  {'、'.join(detail.tags[:10])}")
    if detail.description:
        flat = " ".join(str(detail.description).split())
        if len(flat) > 320:
            flat = flat[:320] + "…"
        lines.append(f"  📝 简介:  {flat}")
    lines.append(sep)
    lines.append(f"  📑 章节 ({len(detail.chapters)}):")
    for chapter in detail.chapters[:chapter_limit]:
        number = chapter.chapter or (str(chapter.index) if chapter.index is not None else "?")
        lang = f" [{chapter.language}]" if chapter.language else ""
        lines.append(f"     第{number}话  {chapter.title}{lang}".rstrip())
    if len(detail.chapters) > chapter_limit:
        lines.append(f"     …还有 {len(detail.chapters) - chapter_limit} 话未显示")
    lines.append(sep)
    return "\n".join(lines)
