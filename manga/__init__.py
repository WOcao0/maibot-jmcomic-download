"""漫画源适配层：按统一接口封装拷贝漫画、MangaDex 与 JM。"""

from .base import (
    Chapter,
    MangaDetail,
    MangaError,
    MangaSource,
    PdfArtifact,
    SearchResult,
    format_manga_detail,
    rating_label,
    select_chapters,
)
from .copymanga import CopyMangaSource
from .hub import MangaHub, detect_source_id, resolve_source_id
from .jm import JmSource
from .mangadex import MangaDexSource

__all__ = [
    "Chapter",
    "CopyMangaSource",
    "JmSource",
    "MangaDetail",
    "MangaDexSource",
    "MangaError",
    "MangaHub",
    "MangaSource",
    "PdfArtifact",
    "SearchResult",
    "format_manga_detail",
    "rating_label",
    "detect_source_id",
    "resolve_source_id",
    "select_chapters",
]
