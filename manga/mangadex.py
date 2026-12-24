"""MangaDex 源：官方 API，按 contentRating 分级过滤。"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Iterable, Sequence
from urllib.parse import urlparse

import requests

from .base import (
    Chapter,
    MangaDetail,
    MangaError,
    MangaSource,
    PdfArtifact,
    SearchResult,
    select_chapters,
)
from ..common import finalize_pdfs

_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_USER_AGENT = "MaiBot-MangaDownload/2.0 (https://github.com/WOcao0/maibot-jmcomic-download)"
_PRIVATE_HOST_PREFIXES = ("127.", "10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.",
                          "172.20.", "172.21.", "172.22.", "172.23.", "172.24.", "172.25.",
                          "172.26.", "172.27.", "172.28.", "172.29.", "172.30.", "172.31.")


def _ensure_remote_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise MangaError("图片地址不是 HTTPS，已拒绝下载。")
    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "::1"} or host.startswith(_PRIVATE_HOST_PREFIXES):
        raise MangaError("图片地址指向本机或内网，已拒绝下载。")
    return url


def _localized(value: Any, preferred: Sequence[str] = ("zh", "zh-hk", "en")) -> str:
    if not isinstance(value, dict) or not value:
        return ""
    for lang in preferred:
        if value.get(lang):
            return str(value[lang])
    return str(next(iter(value.values())) or "")


def _relationship_name(relationships: Iterable[dict[str, Any]], rel_type: str) -> list[str]:
    names: list[str] = []
    for rel in relationships:
        if not isinstance(rel, dict) or rel.get("type") != rel_type:
            continue
        attrs = rel.get("attributes") or {}
        name = attrs.get("name") or attrs.get("fileName")
        if name:
            names.append(str(name))
    return names


class MangaDexSource(MangaSource):
    source_id = "mangadex"
    display_name = "MangaDex"

    def __init__(
        self,
        *,
        api_base: str = "https://api.mangadex.org",
        languages: Sequence[str] | None = None,
        include_suggestive: bool = False,
        timeout_s: int = 20,
        proxy: str = "",
    ) -> None:
        self.api_base = (api_base or "https://api.mangadex.org").rstrip("/")
        self.languages = [str(lang).strip() for lang in (languages or ["zh", "zh-hk", "en"]) if str(lang).strip()]
        self.include_suggestive = bool(include_suggestive)
        self.timeout_s = max(5, min(int(timeout_s or 20), 120))
        self.proxy = (proxy or "").strip()
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": _USER_AGENT, "Accept": "application/json"})
        self._proxies = {"http": self.proxy, "https": self.proxy} if self.proxy else None

    # ------------------------------------------------------------------ 基础

    @staticmethod
    def _ratings(allow_r18: bool, include_suggestive: bool) -> list[str]:
        ratings = ["safe"]
        if allow_r18 or include_suggestive:
            ratings.append("suggestive")
        if allow_r18:
            ratings.extend(["erotica", "pornographic"])
        return ratings

    def _get_json(self, path: str, params: Any) -> dict[str, Any]:
        url = f"{self.api_base}{path}"
        last_error = ""
        for attempt in range(2):
            try:
                response = self._session.get(
                    url, params=params, timeout=self.timeout_s, proxies=self._proxies
                )
            except requests.RequestException as exc:
                last_error = str(exc)
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                raise MangaError(f"MangaDex 请求失败：{last_error}") from exc
            if response.status_code == 429:
                last_error = "请求过于频繁"
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                raise MangaError("MangaDex 请求过于频繁，请稍后再试。")
            if response.status_code >= 400:
                raise MangaError(f"MangaDex 接口错误：HTTP {response.status_code}")
            try:
                data = response.json()
            except ValueError as exc:
                raise MangaError("MangaDex 返回了无法解析的数据。") from exc
            if isinstance(data, dict):
                return data
            raise MangaError("MangaDex 返回结构异常。")
        raise MangaError(f"MangaDex 请求失败：{last_error or '未知错误'}")

    def _localized_pick(self, value: dict[str, Any]) -> str:
        for lang in self.languages or ["zh", "zh-hk", "en"]:
            if value.get(lang):
                return str(value[lang])
        return _localized(value)

    # ------------------------------------------------------------------ 搜索

    def search(
        self,
        keyword: str,
        page: int = 1,
        limit: int = 10,
        *,
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> list[SearchResult]:
        ratings = self._ratings(allow_r18, include_suggestive)
        params: list[tuple[str, str]] = [
            ("title", keyword),
            ("limit", str(max(1, min(int(limit), 50)))),
            ("offset", str(max(0, (max(1, int(page)) - 1) * int(limit)))),
            ("order[relevance]", "desc"),
            ("includes[]", "author"),
            ("includes[]", "artist"),
            ("includes[]", "cover_art"),
        ]
        for rating in ratings:
            params.append(("contentRating[]", rating))
        for lang in self.languages:
            params.append(("availableTranslatedLanguage[]", lang))
        data = self._get_json("/manga", params)
        results: list[SearchResult] = []
        for item in data.get("data", []) or []:
            if not isinstance(item, dict):
                continue
            attrs = item.get("attributes") or {}
            rating = str(attrs.get("contentRating") or "safe").lower()
            if rating not in ratings:
                continue
            title = self._localized_pick(attrs.get("title") or {})
            author_names = _relationship_name(item.get("relationships") or [], "author")
            tags: list[str] = []
            for tag in attrs.get("tags") or []:
                if isinstance(tag, dict):
                    name = self._localized_pick(((tag.get("attributes") or {}).get("name") or {}))
                    if name:
                        tags.append(name)
            results.append(
                SearchResult(
                    source=self.source_id,
                    source_name=self.display_name,
                    id=str(item.get("id") or ""),
                    title=title,
                    author="、".join(author_names),
                    tags=tuple(tags),
                    rating=rating,
                    url=f"https://mangadex.org/title/{item.get('id')}",
                    extra={"status": str(attrs.get("status") or "")},
                )
            )
        return results

    # ------------------------------------------------------------------ 详情/章节

    def _resolve_id(self, target: str) -> str:
        match = _UUID_RE.search(str(target or ""))
        if not match:
            raise MangaError("MangaDex 需要漫画 UUID 或作品链接。")
        return match.group(0)

    def _fetch_chapters(
        self, manga_id: str, ratings: Sequence[str]
    ) -> list[Chapter]:
        chapters: list[Chapter] = []
        offset = 0
        while offset < 500:
            params: list[tuple[str, str]] = [
                ("limit", "100"),
                ("offset", str(offset)),
                ("order[chapter]", "asc"),
                ("includes[]", "scanlation_group"),
            ]
            for lang in self.languages:
                params.append(("translatedLanguage[]", lang))
            for rating in ratings:
                params.append(("contentRating[]", rating))
            data = self._get_json(f"/manga/{manga_id}/feed", params)
            items = data.get("data") or []
            if not isinstance(items, list) or not items:
                break
            for item in items:
                if not isinstance(item, dict):
                    continue
                attrs = item.get("attributes") or {}
                pages = int(attrs.get("pages") or 0)
                if pages <= 0 or attrs.get("externalUrl") or attrs.get("isUnavailable"):
                    continue
                chapter_text = str(attrs.get("chapter") or "").strip()
                try:
                    index = int(chapter_text) if chapter_text.isdigit() else None
                except ValueError:
                    index = None
                title = str(attrs.get("title") or "").strip()
                if not title:
                    title = f"第{chapter_text}话" if chapter_text else "未命名章节"
                chapters.append(
                    Chapter(
                        id=str(item.get("id") or ""),
                        index=index,
                        title=title,
                        chapter=chapter_text,
                        language=str(attrs.get("translatedLanguage") or ""),
                        pages=pages,
                    )
                )
            total = int(data.get("total") or 0)
            if len(items) < 100 or offset + len(items) >= total:
                break
            offset += len(items)

        def sort_key(chapter: Chapter) -> tuple[float, str, str]:
            try:
                numeric = float(chapter.chapter) if chapter.chapter else float("inf")
            except ValueError:
                numeric = float("inf")
            return (numeric, chapter.language, chapter.id)

        chapters.sort(key=sort_key)
        return chapters

    def detail(
        self,
        target: str,
        *,
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> MangaDetail:
        ratings = self._ratings(allow_r18, include_suggestive)
        manga_id = self._resolve_id(target)
        data = self._get_json(
            f"/manga/{manga_id}",
            [
                ("includes[]", "author"),
                ("includes[]", "artist"),
                ("includes[]", "cover_art"),
            ],
        )
        item = data.get("data")
        if not isinstance(item, dict):
            raise MangaError("MangaDex 没有找到这部作品。")
        attrs = item.get("attributes") or {}
        rating = str(attrs.get("contentRating") or "safe").lower()
        if rating not in ratings:
            raise MangaError(
                f"该作品分级为 {rating}，当前设置未允许访问；开启 R18 或包含 suggestive 后重试。"
            )
        title = self._localized_pick(attrs.get("title") or {})
        description = self._localized_pick(attrs.get("description") or {})
        author_names = _relationship_name(item.get("relationships") or [], "author")
        tags: list[str] = []
        for tag in attrs.get("tags") or []:
            if isinstance(tag, dict):
                name = self._localized_pick(((tag.get("attributes") or {}).get("name") or {}))
                if name:
                    tags.append(name)
        chapters = self._fetch_chapters(manga_id, ratings)
        return MangaDetail(
            source=self.source_id,
            source_name=self.display_name,
            id=manga_id,
            title=title,
            author="、".join(author_names),
            description=description,
            tags=tuple(tags),
            rating=rating,
            url=f"https://mangadex.org/title/{manga_id}",
            status=str(attrs.get("status") or ""),
            chapters=tuple(chapters),
        )

    # ------------------------------------------------------------------ 下载

    def _download_chapter_images(
        self, chapter: Chapter, image_dir: Path, image_threads: int
    ) -> tuple[list[Path], list[str]]:
        data = self._get_json(f"/at-home/server/{chapter.id}", None)
        base_url = str(data.get("baseUrl") or "").rstrip("/")
        chapter_data = data.get("chapter") or {}
        hash_value = str(chapter_data.get("hash") or "")
        files = chapter_data.get("data") or []
        mode = "data"
        if not files:
            files = chapter_data.get("dataSaver") or []
            mode = "data-saver"
        if not base_url or not hash_value or not files:
            raise MangaError(f"章节 {chapter.title} 没有可用图片。")
        image_dir.mkdir(parents=True, exist_ok=True)

        def fetch(page: int, filename: str) -> tuple[int, Path | None, str]:
            url = _ensure_remote_url(f"{base_url}/{mode}/{hash_value}/{filename}")
            path = image_dir / f"{page:04d}{Path(filename).suffix or '.jpg'}"
            if path.is_file() and path.stat().st_size > 100:
                return page, path, ""
            last_error = ""
            for attempt in range(2):
                try:
                    response = requests.get(
                        url,
                        headers={"User-Agent": _USER_AGENT},
                        timeout=self.timeout_s,
                        proxies=self._proxies,
                    )
                    if response.status_code == 200 and response.content:
                        path.write_bytes(response.content)
                        return page, path, ""
                    last_error = f"HTTP {response.status_code}"
                except requests.RequestException as exc:
                    last_error = str(exc)
                if attempt == 0:
                    time.sleep(0.5)
            return page, None, last_error or "下载失败"

        downloaded: list[tuple[int, Path]] = []
        errors: list[str] = []
        workers = max(1, min(int(image_threads or 8), 16, len(files)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(fetch, index, str(name)) for index, name in enumerate(files, start=1)]
            for future in as_completed(futures):
                page, path, error = future.result()
                if path is not None:
                    downloaded.append((page, path))
                else:
                    errors.append(f"第{page}页下载失败（{error}）")
        downloaded.sort(key=lambda item: item[0])
        return [path for _page, path in downloaded], errors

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
        if detail is None:
            detail = self.detail(target, allow_r18=allow_r18, include_suggestive=include_suggestive)
        selected, notice = select_chapters(detail.chapters, chapters, max_chapters)
        if not selected:
            raise MangaError(notice or "该作品没有可下载的章节。")
        entries: list[tuple[str, list[Path]]] = []
        notes: list[str] = []
        image_root = workdir / "images"
        for index, chapter in enumerate(selected, start=1):
            chapter_label = f"第{chapter.chapter or chapter.index or index}话"
            if chapter.language:
                chapter_label += f" [{chapter.language}]"
            title = f"{detail.title} - {chapter_label}"
            if chapter.title and chapter.title not in {chapter_label, f"第{chapter.chapter}话"}:
                title += f" {chapter.title}"
            image_dir = image_root / f"ch-{index:02d}-{chapter.id[:8]}"
            try:
                image_paths, errors = self._download_chapter_images(chapter, image_dir, image_threads)
            except MangaError as exc:
                notes.append(f"{chapter_label} 下载失败：{exc}")
                continue
            if errors:
                notes.append(f"{chapter_label} 有 {len(errors)} 张图片下载失败")
            if image_paths:
                entries.append((title, image_paths))
        if not entries:
            raise MangaError("没有下载到任何图片。" + ("（" + "；".join(notes) + "）" if notes else ""))
        artifacts, pdf_notes = finalize_pdfs(
            entries,
            workdir,
            jpeg_quality=jpeg_quality,
            encrypt_pdf=encrypt_pdf,
            password_length=password_length,
        )
        notes.extend(pdf_notes)
        combined = "；".join(part for part in [notice, *notes] if part)
        return artifacts, combined
