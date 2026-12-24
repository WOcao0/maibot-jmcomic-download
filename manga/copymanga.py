"""拷贝漫画（CopyManga）源：中文全年龄漫画。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import random
import re
import string
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence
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

_SECRET_B64 = "M2FmMDg1OTAzMTEwMzJlZmUwNjYwNTUwYTA1NjNhNTM="
_SECRET = base64.b64decode(_SECRET_B64)
_IMAGE_UA = "COPY/3.0.0"
_PRIVATE_HOST_PREFIXES = ("127.", "10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.",
                          "172.20.", "172.21.", "172.22.", "172.23.", "172.24.", "172.25.",
                          "172.26.", "172.27.", "172.28.", "172.29.", "172.30.", "172.31.")
_CHAPTER_NUMBER_RE = re.compile(r"第\s*(\d+)\s*[话話章]")
_IMAGE_SIZE_RE = re.compile(r"([./])c\d+x\.", re.IGNORECASE)


def _ensure_remote_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise MangaError("图片地址不是 HTTPS，已拒绝下载。")
    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "::1"} or host.startswith(_PRIVATE_HOST_PREFIXES):
        raise MangaError("图片地址指向本机或内网，已拒绝下载。")
    return url


class CopyMangaSource(MangaSource):
    source_id = "copymanga"
    display_name = "拷贝漫画"

    def __init__(
        self,
        *,
        api_base: str = "https://api.copy202601.com",
        image_quality: int = 1500,
        timeout_s: int = 20,
        proxy: str = "",
        token: str = "",
    ) -> None:
        self.api_base = (api_base or "https://api.copy202601.com").rstrip("/")
        self.image_quality = max(800, min(int(image_quality or 1500), 1500))
        self.timeout_s = max(5, min(int(timeout_s or 20), 120))
        self.proxy = (proxy or "").strip()
        self.token = (token or "").strip()
        self._proxies = {"http": self.proxy, "https": self.proxy} if self.proxy else None

    # ------------------------------------------------------------------ 请求头

    def _headers(self) -> dict[str, str]:
        ts = str(int(time.time()))
        signature = hmac.new(_SECRET, ts.encode(), hashlib.sha256).hexdigest()
        device = (
            random.choice(string.ascii_uppercase)
            + random.choice(string.ascii_uppercase)
            + random.choice(string.digits)
            + random.choice(string.ascii_uppercase)
            + "."
            + "".join(random.choice(string.digits) for _ in range(6))
            + "."
            + "".join(random.choice(string.digits) for _ in range(3))
        )
        return {
            "User-Agent": "COPY/3.0.6",
            "source": "copyApp",
            "deviceinfo": f"{random.randint(1000000, 9999999)}V-{random.randint(1000, 9999)}",
            "dt": datetime.now().strftime("%Y.%m.%d"),
            "platform": "3",
            "referer": "com.copymanga.app-3.0.6",
            "version": "3.0.6",
            "device": device,
            "pseudoid": "".join(random.choice(string.ascii_letters + string.digits) for _ in range(16)),
            "Accept": "application/json",
            "region": "0",
            "authorization": f"Token {self.token}" if self.token else "Token",
            "umstring": "b4c89ca4104ea9a97750314d791520ac",
            "x-auth-timestamp": ts,
            "x-auth-signature": signature,
        }

    def _get_json(self, path: str, params: Any = None) -> dict[str, Any]:
        url = f"{self.api_base}{path}"
        last_error = ""
        for attempt in range(2):
            try:
                response = requests.get(
                    url,
                    params=params,
                    headers=self._headers(),
                    timeout=self.timeout_s,
                    proxies=self._proxies,
                )
            except requests.RequestException as exc:
                last_error = str(exc)
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                raise MangaError(f"拷贝漫画请求失败：{last_error}") from exc
            try:
                data = response.json()
            except ValueError:
                last_error = f"HTTP {response.status_code}"
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                raise MangaError(f"拷贝漫画返回异常（{last_error}）") from exc
            if not isinstance(data, dict):
                raise MangaError("拷贝漫画返回结构异常。")
            code = data.get("code")
            if code == 210:
                message = str(data.get("message") or "接口触发风控或限流")
                last_error = message
                if ("破解" in message or "正版" in message) and attempt == 0:
                    continue
                raise MangaError(f"拷贝漫画接口受限：{message[:160]}")
            if code not in (200, None):
                raise MangaError(f"拷贝漫画接口错误（{code}）：{data.get('message') or '未知错误'}")
            results = data.get("results")
            return results if isinstance(results, dict) else {"value": results}
        raise MangaError(f"拷贝漫画请求失败：{last_error or '未知错误'}")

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
        del allow_r18, include_suggestive
        limit = max(1, min(int(limit), 30))
        page = max(1, int(page))
        results = self._get_json(
            "/api/v3/search/comic",
            {"limit": limit, "offset": (page - 1) * limit, "q": keyword, "q_type": ""},
        )
        items = results.get("list") or []
        out: list[SearchResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            path_word = str(item.get("path_word") or "").strip()
            title = str(item.get("name") or "").strip()
            if not path_word or not title:
                continue
            authors = []
            for author in item.get("author") or []:
                if isinstance(author, dict) and author.get("name"):
                    authors.append(str(author["name"]))
            out.append(
                SearchResult(
                    source=self.source_id,
                    source_name=self.display_name,
                    id=path_word,
                    title=title,
                    author="、".join(authors),
                    rating="safe",
                    url=f"https://www.mangacopy.com/comic/{path_word}",
                    extra={"cover": str(item.get("cover") or "")},
                )
            )
        return out[:limit]

    # ------------------------------------------------------------------ 详情/章节

    def _resolve_path(self, target: str) -> str:
        text = str(target or "").strip()
        if not text:
            raise MangaError("请提供拷贝漫画的作品标识或链接。")
        match = re.search(r"/comic/([A-Za-z0-9_]+)", text)
        if match:
            return match.group(1)
        match = re.search(r"([A-Za-z0-9_]+)", text)
        if match:
            return match.group(1)
        raise MangaError("无法识别拷贝漫画作品标识。")

    @staticmethod
    def _chapter_index(item: dict[str, Any], fallback: int) -> int:
        raw = item.get("index")
        if isinstance(raw, int):
            return raw + 1
        if isinstance(raw, str) and raw.strip().isdigit():
            return int(raw.strip()) + 1
        match = _CHAPTER_NUMBER_RE.search(str(item.get("name") or ""))
        if match:
            return int(match.group(1))
        return fallback

    def _fetch_chapters(self, path_word: str, groups: dict[str, Any]) -> list[Chapter]:
        chapters: list[Chapter] = []
        seen: set[str] = set()
        group_items = [g for g in groups.values() if isinstance(g, dict)] if isinstance(groups, dict) else []
        if not group_items:
            group_items = [{"path_word": "default"}]
        for group in group_items:
            group_path = str(group.get("path_word") or "default")
            offset = 0
            while offset < 1000:
                results = self._get_json(
                    f"/api/v3/comic/{path_word}/group/{group_path}/chapters",
                    {"limit": 100, "offset": offset, "in_mainland": "true", "request_id": ""},
                )
                items = results.get("list") or []
                if not items:
                    break
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    uuid = str(item.get("uuid") or "").strip()
                    if not uuid or uuid in seen:
                        continue
                    seen.add(uuid)
                    name = str(item.get("name") or "").strip() or f"第{len(chapters) + 1}话"
                    chapters.append(
                        Chapter(
                            id=uuid,
                            index=self._chapter_index(item, len(chapters) + 1),
                            title=name,
                            chapter=str(self._chapter_index(item, len(chapters) + 1)),
                            language="zh",
                        )
                    )
                total = int(results.get("total") or 0)
                offset += len(items)
                if offset >= total:
                    break
        chapters.sort(key=lambda ch: (ch.index if ch.index is not None else 10**9, ch.id))
        return chapters

    def detail(
        self,
        target: str,
        *,
        allow_r18: bool = False,
        include_suggestive: bool = False,
    ) -> MangaDetail:
        del allow_r18, include_suggestive
        path_word = self._resolve_path(target)
        results = self._get_json(f"/api/v3/comic2/{path_word}", {"platform": 1})
        comic = results.get("comic")
        if not isinstance(comic, dict):
            raise MangaError("拷贝漫画没有找到这部作品。")
        groups = results.get("groups") or {}
        chapters = self._fetch_chapters(path_word, groups)
        authors = []
        for author in comic.get("author") or []:
            if isinstance(author, dict) and author.get("name"):
                authors.append(str(author["name"]))
        status = comic.get("status")
        if isinstance(status, dict):
            status_text = str(status.get("display") or "")
        else:
            status_text = str(status or "")
        return MangaDetail(
            source=self.source_id,
            source_name=self.display_name,
            id=path_word,
            title=str(comic.get("name") or ""),
            author="、".join(authors),
            description=str(comic.get("brief") or ""),
            rating="safe",
            url=f"https://www.mangacopy.com/comic/{path_word}",
            status=status_text,
            chapters=tuple(chapters),
        )

    # ------------------------------------------------------------------ 下载

    def _chapter_images(self, path_word: str, chapter_uuid: str) -> list[str]:
        results = self._get_json(
            f"/api/v3/comic/{path_word}/chapter2/{chapter_uuid}",
            {"in_mainland": "true", "request_id": ""},
        )
        chapter = results.get("chapter") or {}
        contents = chapter.get("contents") or []
        words = chapter.get("words") or []
        urls: list[str] = []
        for item in contents:
            if isinstance(item, dict) and item.get("url"):
                url = str(item["url"])
                if self.image_quality != 800:
                    url = _IMAGE_SIZE_RE.sub(rf"\1c{self.image_quality}x.", url)
                urls.append(_ensure_remote_url(url))
        if not urls:
            raise MangaError("章节不可用或没有图片（可能需要登录或为付费内容）。")
        if len(words) == len(urls):
            ordered: list[str | None] = [None] * len(urls)
            ok = True
            for index, position in enumerate(words):
                if isinstance(position, int) and 0 <= position < len(urls):
                    ordered[position] = urls[index]
                else:
                    ok = False
                    break
            if ok and all(ordered):
                urls = [str(u) for u in ordered if u]
        return urls

    def _download_chapter_images(
        self, urls: Sequence[str], image_dir: Path, image_threads: int
    ) -> tuple[list[Path], list[str]]:
        image_dir.mkdir(parents=True, exist_ok=True)

        def fetch(page: int, url: str) -> tuple[int, Path | None, str]:
            suffix = Path(urlparse(url).path).suffix or ".jpg"
            path = image_dir / f"{page:04d}{suffix}"
            if path.is_file() and path.stat().st_size > 100:
                return page, path, ""
            last_error = ""
            for attempt in range(2):
                try:
                    response = requests.get(
                        url,
                        headers={"User-Agent": _IMAGE_UA},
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
        workers = max(1, min(int(image_threads or 8), 8, len(urls)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(fetch, page, url) for page, url in enumerate(urls, start=1)]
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
            chapter_label = chapter.title or f"第{chapter.index or index}话"
            title = f"{detail.title} - {chapter_label}"
            try:
                urls = self._chapter_images(detail.id, chapter.id)
                image_paths, errors = self._download_chapter_images(
                    urls, image_root / f"ch-{index:02d}", image_threads
                )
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
