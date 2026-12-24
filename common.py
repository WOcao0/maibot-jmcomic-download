"""公共工具：PDF 合成/加密、文件清理、章节表达式解析。"""

from __future__ import annotations

import re
import secrets
import shutil
import string
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

_PASSWORD_ALPHABET = string.ascii_letters + string.digits


class MangaError(Exception):
    """可直接回给用户的可读错误。"""


@dataclass(frozen=True)
class PdfArtifact:
    """一个待发送的 PDF 产物。``password`` 为 None 表示未加密。"""

    name: str
    path: Path
    password: str | None = None


def ensure_pdf_dependencies(encrypt: bool) -> None:
    """确认转 PDF 与（可选）加密所需的依赖。"""
    missing: list[str] = []
    try:
        import img2pdf  # noqa: F401
    except ImportError:
        missing.append("img2pdf")
    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        missing.append("Pillow")
    if encrypt:
        try:
            import pikepdf  # noqa: F401
        except ImportError:
            missing.append("pikepdf")
    if missing:
        packages = " ".join(missing)
        raise MangaError(
            f"缺少 PDF 依赖：{', '.join(missing)}。请在 MaiBot 的 Python 环境执行：pip install {packages}"
        )


def generate_pdf_password(length: int = 12) -> str:
    """生成只含字母和数字的随机密码，至少包含一个字母和一个数字。"""
    try:
        size = int(length)
    except (TypeError, ValueError):
        size = 12
    size = max(8, min(size, 64))
    chars = [secrets.choice(string.ascii_letters), secrets.choice(string.digits)]
    chars.extend(secrets.choice(_PASSWORD_ALPHABET) for _ in range(size - 2))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def encrypt_pdf_file(pdf_path: Path, password: str) -> None:
    """用 pikepdf 对 PDF 做 AES 加密（用户密码与 owner 密码相同）。"""
    import pikepdf

    with pikepdf.open(pdf_path, allow_overwriting_input=True) as pdf:
        pdf.save(pdf_path, encryption=pikepdf.Encryption(user=password, owner=password))


def _write_jpeg_for_pdf(image: Any, destination: Path, quality: int) -> Path:
    """把 WebP 等非 PDF 原生图片转成适合嵌入 PDF 的 JPEG。"""
    from PIL import Image

    image.seek(0)
    if image.mode in {"RGBA", "LA"} or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        converted = background
    else:
        converted = image.convert("RGB")
    converted.save(destination, format="JPEG", quality=quality, optimize=True, progressive=False)
    return destination


def build_pdf_from_images(image_paths: Sequence[Path], output_path: Path, jpeg_quality: int = 70) -> None:
    """把图片按顺序合成 PDF。

    JPEG/PNG 原样交给 img2pdf；WebP 等不支持的格式先转成 JPEG，
    避免 img2pdf 把 WebP 无损转成 PNG 导致 PDF 体积暴涨。
    """
    import img2pdf
    from PIL import Image

    if not image_paths:
        raise MangaError("没有可用于生成 PDF 的图片。")
    quality = max(50, min(int(jpeg_quality), 95))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".manga-pdf-", dir=str(output_path.parent)) as temp_dir:
        temp_root = Path(temp_dir)
        prepared: list[str] = []
        for index, source_path in enumerate(image_paths):
            try:
                with Image.open(source_path) as image:
                    image_format = (image.format or "").upper()
                    if image_format in {"JPEG", "JPG", "PNG"}:
                        prepared.append(str(source_path))
                    else:
                        jpeg_path = _write_jpeg_for_pdf(image, temp_root / f"{index:04d}.jpg", quality)
                        prepared.append(str(jpeg_path))
            except Exception as exc:  # noqa: BLE001
                raise MangaError(f"无法读取图片 {Path(source_path).name}：{exc}") from exc

        try:
            pdf_bytes = img2pdf.convert(prepared)
        except Exception:
            valid: list[str] = []
            for path in prepared:
                try:
                    img2pdf.convert([path])
                    valid.append(path)
                except Exception:  # noqa: BLE001
                    continue
            if not valid:
                raise MangaError("图片全部无法转换为 PDF。")
            pdf_bytes = img2pdf.convert(valid)
        output_path.write_bytes(pdf_bytes)


def sanitize_filename(name: str, max_length: int = 60) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", str(name or "")).strip(" .")
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned or "comic"


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def parse_chapter_spec(spec: str) -> list[int] | None:
    """解析章节选择表达式。

    返回 None 表示「全部章节」；否则返回升序的「第几话」列表。
    支持 ``3``、``1-5``、``1,3,5``、``1-3,7``。
    """
    text = (spec or "").strip().lower()
    if not text or text in {"all", "全部", "*"}:
        return None

    indexes: set[int] = set()
    for piece in re.split(r"[,，、\s]+", text):
        if not piece:
            continue
        range_match = re.fullmatch(r"(\d+)\s*[-~]\s*(\d+)", piece)
        if range_match:
            start, end = int(range_match.group(1)), int(range_match.group(2))
            if start > end:
                start, end = end, start
            if end - start > 200:
                raise MangaError("章节范围过大，一次最多选择 200 话。")
            indexes.update(range(start, end + 1))
            continue
        if piece.isdigit():
            indexes.add(int(piece))
            continue
        raise MangaError(f"无法识别的章节表达：{piece}")
    return sorted(indexes) if indexes else None


def finalize_pdfs(
    entries: Sequence[tuple[str, Sequence[Path]]],
    workdir: Path,
    *,
    jpeg_quality: int = 70,
    encrypt_pdf: bool = True,
    password_length: int = 12,
) -> tuple[list[PdfArtifact], list[str]]:
    """把 ``(标题, 图片路径列表)`` 批量合成 PDF，可选共用一个随机密码。

    返回 ``(产物列表, 失败提示列表)``；成功的章节会清理源图片。
    """
    ensure_pdf_dependencies(encrypt_pdf)
    pdf_dir = workdir / "pdf"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    shared_password = generate_pdf_password(password_length) if encrypt_pdf else None
    artifacts: list[PdfArtifact] = []
    notes: list[str] = []
    used_names: set[str] = set()
    for index, (title, image_paths) in enumerate(entries, start=1):
        if not image_paths:
            notes.append(f"{title or '有一话'}没有可用图片")
            continue
        base_name = sanitize_filename(title)
        display_name = f"{base_name}.pdf"
        suffix = 2
        while display_name in used_names:
            display_name = f"{base_name} ({suffix}).pdf"
            suffix += 1
        used_names.add(display_name)
        pdf_path = pdf_dir / f"pdf-{index:02d}-{uuid.uuid4().hex[:8]}.pdf"
        try:
            build_pdf_from_images(image_paths, pdf_path, jpeg_quality=jpeg_quality)
            if shared_password:
                encrypt_pdf_file(pdf_path, shared_password)
        except Exception as exc:  # noqa: BLE001 - 单话失败继续其它话
            notes.append(f"{display_name} 生成失败")
            try:
                pdf_path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        artifacts.append(PdfArtifact(name=display_name, path=pdf_path, password=shared_password))
        for image_path in image_paths:
            try:
                image_path.unlink(missing_ok=True)
            except OSError:
                pass
    return artifacts, notes
