"""漫画源路由：按配置启用源、自动识别目标属于哪个源。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Sequence

from .base import MangaDetail, MangaError, MangaSource, PdfArtifact, SearchResult

_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_SOURCE_ALIASES = {
    "copymanga": "copymanga",
    "copy": "copymanga",
    "copy-manga": "copymanga",
    "拷贝": "copymanga",
    "拷贝漫画": "copymanga",
    "mangadex": "mangadex",
    "md": "mangadex",
    "mdx": "mangadex",
    "jm": "jm",
    "jmcomic": "jm",
    "禁漫": "jm",
    "禁漫天堂": "jm",
}


def resolve_source_id(raw: str) -> str:
    """把用户输入的源名/别名规范化为内部 id；空串返回空串。"""
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    if text in _SOURCE_ALIASES:
        return _SOURCE_ALIASES[text]
    raise MangaError(f"未知漫画源：{raw}（可用：copymanga、mangadex、jm）")


def detect_source_id(target: str) -> str:
    """根据目标格式猜测源；猜不准时返回空串。"""
    text = str(target or "").strip()
    if not text:
        return ""
    lower = text.lower()
    if "mangadex.org" in lower or _UUID_RE.search(text):
        return "mangadex"
    if "copymanga" in lower or "mangacopy" in lower or "copy-manga" in lower:
        return "copymanga"
    if "/album/" in lower or "/photo/" in lower or re.fullmatch(r"[ap]?\d+", lower):
        return "jm"
    if "jmcomic" in lower or "18comic" in lower:
        return "jm"
    if re.fullmatch(r"[A-Za-z0-9_\-]+", text):
        return "copymanga"
    return ""


class MangaHub:
    """持有已启用的漫画源，对外提供搜索/详情/下载路由。"""

    def __init__(self, sources: Sequence[MangaSource]) -> None:
        self._sources: dict[str, MangaSource] = {source.source_id: source for source in sources}

    @property
    def source_ids(self) -> list[str]:
        return list(self._sources)

    def has_source(self, source_id: str) -> bool:
        return source_id in self._sources

    def _select_source(self, source_id: str, target: str = "") -> MangaSource:
        normalized = resolve_source_id(source_id) if source_id else detect_source_id(target)
        if not normalized:
            raise MangaError("无法判断这部漫画来自哪个源，请用 source 指定 copymanga / mangadex / jm。")
        source = self._sources.get(normalized)
        if source is None:
            enabled = "、".join(self.source_ids) or "（无）"
            raise MangaError(f"漫画源 {normalized} 未启用；当前已启用：{enabled}。")
        return source

    def list_sources(self) -> str:
        names = []
        for source in self._sources.values():
            names.append(f"{source.source_id}（{source.display_name}）")
        return "、".join(names) if names else "（未启用任何漫画源）"

    def search(
        self,
        keyword: str,
        page: int = 1,
        limit: int = 12,
        *,
        source_id: str = "",
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> tuple[list[SearchResult], list[str]]:
        errors: list[str] = []
        if source_id:
            source = self._select_source(source_id)
            if getattr(source, "r18_only", False) and not allow_r18:
                raise MangaError(f"{source.display_name} 是 R18 源，当前会话未开启 R18 或不在允许名单。")
            try:
                return source.search(
                    keyword,
                    page,
                    limit,
                    allow_r18=allow_r18,
                    include_suggestive=include_suggestive,
                ), errors
            except MangaError:
                raise
        candidates = [
            source
            for source in self._sources.values()
            if not (getattr(source, "r18_only", False) and not allow_r18)
        ]
        if not candidates:
            raise MangaError("当前没有可用的漫画源（JM 为 R18 源，需开启 R18 后才能使用）。")
        per_source = max(3, int(limit) // max(1, len(candidates)))
        collected: list[SearchResult] = []
        for source in candidates:
            try:
                collected.extend(
                    source.search(
                        keyword,
                        page,
                        per_source,
                        allow_r18=allow_r18,
                        include_suggestive=include_suggestive,
                    )
                )
            except MangaError as exc:
                errors.append(f"{source.display_name}：{exc}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{source.display_name}：{exc}")
        return collected[: max(1, int(limit))], errors

    def detail(
        self,
        target: str,
        *,
        source_id: str = "",
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> MangaDetail:
        source = self._select_source(source_id, target)
        if getattr(source, "r18_only", False) and not allow_r18:
            raise MangaError(f"{source.display_name} 是 R18 源，当前会话未开启 R18 或不在允许名单。")
        return source.detail(
            target,
            allow_r18=allow_r18,
            include_suggestive=include_suggestive,
        )

    def download(
        self,
        target: str,
        chapters: str,
        workdir: Path,
        *,
        source_id: str = "",
        allow_r18: bool = False,
        include_suggestive: bool = False,
        max_chapters: int = 5,
        jpeg_quality: int = 70,
        encrypt_pdf: bool = True,
        password_length: int = 12,
        image_threads: int = 8,
        detail: MangaDetail | None = None,
    ) -> tuple[MangaSource, list[PdfArtifact], str]:
        source = self._select_source(source_id, target)
        if getattr(source, "r18_only", False) and not allow_r18:
            raise MangaError(f"{source.display_name} 是 R18 源，当前会话未开启 R18 或不在允许名单。")
        artifacts, warning = source.download(
            target,
            chapters,
            workdir,
            allow_r18=allow_r18,
            include_suggestive=include_suggestive,
            max_chapters=max_chapters,
            jpeg_quality=jpeg_quality,
            encrypt_pdf=encrypt_pdf,
            password_length=password_length,
            image_threads=image_threads,
            detail=detail,
        )
        return source, artifacts, warning
