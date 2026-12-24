"""JM（禁漫天堂）源：R18 源，默认不可见。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..jm_client import (
    JMComicService,
    JMError,
    parse_album_id,
    parse_target,
)
from .base import Chapter, MangaDetail, MangaSource, PdfArtifact, SearchResult


class JmSource(MangaSource):
    source_id = "jm"
    display_name = "禁漫天堂 (JM)"
    r18_only = True

    def __init__(self, service: JMComicService) -> None:
        self._service = service

    @staticmethod
    def _require_r18(allow_r18: bool) -> None:
        if not allow_r18:
            raise JMError("JM 是 R18 漫画源；当前未开启 R18 或当前会话不在允许名单，已拒绝访问。")

    def search(
        self,
        keyword: str,
        page: int = 1,
        limit: int = 10,
        *,
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> list[SearchResult]:
        del include_suggestive
        self._require_r18(allow_r18)
        items = self._service.search(keyword, page, limit)
        results: list[SearchResult] = []
        for item in items:
            results.append(
                SearchResult(
                    source=self.source_id,
                    source_name=self.display_name,
                    id=str(item.get("id") or ""),
                    title=str(item.get("name") or ""),
                    author=str(item.get("author") or ""),
                    tags=tuple(str(t) for t in (item.get("tags") or [])),
                    rating="pornographic",
                    extra={"category": str(item.get("category") or "")},
                )
            )
        return results

    def detail(
        self,
        target: str,
        *,
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> MangaDetail:
        del include_suggestive
        self._require_r18(allow_r18)
        album_id = parse_album_id(target)
        if album_id is None:
            raise JMError("请提供 JM 本子 ID 或本子链接（/album/ 开头）。")
        album = self._service.album_detail(album_id)
        chapters: list[Chapter] = []
        for pid, index, name in JMComicService.chapter_entries(album):
            try:
                numeric = int(str(index))
            except (TypeError, ValueError):
                numeric = None
            chapters.append(
                Chapter(
                    id=str(pid),
                    index=numeric,
                    title=str(name or ""),
                    chapter=str(index),
                    language="zh",
                )
            )
        url = ""
        try:
            import jmcomic

            url = jmcomic.JmcomicText.format_album_url(album_id)
        except Exception:  # noqa: BLE001
            pass
        authors = "、".join(str(a) for a in (getattr(album, "authors", None) or []) if a)
        tags = tuple(str(t) for t in (getattr(album, "tags", None) or []) if t)
        return MangaDetail(
            source=self.source_id,
            source_name=self.display_name,
            id=str(album_id),
            title=str(getattr(album, "name", "") or ""),
            author=authors,
            description=str(getattr(album, "description", "") or ""),
            tags=tags,
            rating="pornographic",
            url=url,
            chapters=tuple(chapters),
            extra={},
        )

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
        del include_suggestive, image_threads, detail
        self._require_r18(allow_r18)
        parsed = parse_target(target)
        if parsed is None:
            raise JMError("没能识别出本子 ID，请发本子 ID 或链接。")
        mode, jm_id = parsed
        notice = ""
        if mode == "photo":
            photo_ids = [jm_id]
        else:
            album = self._service.album_detail(jm_id)
            photo_ids, notice = self._service.select_photos(album, chapters, max_chapters)
            if not photo_ids:
                raise JMError(notice or f"本子 {jm_id} 没有可下载的章节。")
        artifacts, warning = self._service.download(
            photo_ids,
            workdir,
            jpeg_quality=jpeg_quality,
            encrypt_pdf=encrypt_pdf,
            password_length=password_length,
        )
        combined = "；".join(part for part in (notice, warning) if part)
        return artifacts, combined
