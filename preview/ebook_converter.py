"""Multi-format ebook inspection, Markdown conversion, and independent validation."""
from __future__ import annotations

import base64
import hashlib
import html as html_lib
import json
import os
import posixpath
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

try:
    import charset_normalizer
except ImportError:  # pragma: no cover
    charset_normalizer = None

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.ebook_inline_icon_normalizer import normalize_pandoc_ast_inline_icons
from adapters.validate_docx_markdown import validate as validate_docx
from adapters.workflow_a_docx import execute_docx
from workbench.single_book_server import APIError, file_identity, fixed_path

IMAGE_TYPES = {
    ".apng": "image/apng",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".webp": "image/webp",
}
IMAGE_MIME_TO_EXT = {
    "image/apng": ".apng",
    "image/avif": ".avif",
    "image/bmp": ".bmp",
    "image/x-ms-bmp": ".bmp",
    "image/gif": ".gif",
    "image/x-icon": ".ico",
    "image/vnd.microsoft.icon": ".ico",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/svg+xml": ".svg",
    "image/tiff": ".tiff",
    "image/webp": ".webp",
}

MAX_ZIP_ENTRIES = 20000
MAX_ZIP_UNCOMPRESSED = 1024 * 1024 * 1024
MAX_DATA_IMAGE_BYTES = 32 * 1024 * 1024
MAX_TEXT_BYTES = 256 * 1024 * 1024

ALLOWED_FONT_OBFUSCATION = {
    "http://ns.adobe.com/pdf/enc#RC",
    "http://www.idpf.org/2008/embedding",
}
FONT_SUFFIXES = {".ttf", ".otf", ".woff", ".woff2", ".eot"}

CHAPTER_LINE = re.compile(
    r"^(?:"
    r"第[零一二三四五六七八九十百千万两0-9]{1,8}[章节回卷篇部集](?:[\s:：、.\-].{0,45})?"
    r"|Chapter\s+(?:\d+|[IVXLCDM]+)(?:[\s:：.\-].{0,45})?"
    r"|(?:序言?|自序|前言|引言|导言|楔子|内容简介|尾声|后记|跋|番外|附录[A-Z0-9一二三四五六七八九十]*)(?:[\s:：].{0,35})?"
    r")$",
    re.IGNORECASE,
)
MARKDOWN_IMAGE = re.compile(r'!\[[^\]]*\]\(([^)\s]+)(?:\s+(?:"(?:[^"\\]|\\.)*"|' + r"'(?:[^'\\]|\\.)*'))?\)")
HTML_IMG_SRC = re.compile(r'<img\b[^>]*\bsrc\s*=\s*(?:"([^"]+)"|' + r"'([^']+)'|([^\s>]+))", re.IGNORECASE)
SVG_IMAGE_HREF = re.compile(r'<image\b[^>]*\b(?:xlink:)?href\s*=\s*(?:"([^"]+)"|' + r"'([^']+)'|([^\s>]+))", re.IGNORECASE)
DATA_IMAGE_URI = re.compile(r"^data:(image/[a-z0-9.+-]+)(?:;[a-z0-9.=-]+)*;base64,(.+)$", re.IGNORECASE | re.DOTALL)
MOBI_RECINDEX = re.compile(r'(<img\b[^>]*?)\brecindex\s*=\s*(?:"(\d+)"|' + r"'(\d+)'|(\d+))", re.IGNORECASE)
XML_ENCODING = re.compile(br"^<\?xml[^>]*\bencoding=['\"]?([A-Za-z0-9._-]+)['\"]?")


@dataclass(frozen=True)
class FormatSpec:
    format_id: str
    label: str
    extensions: tuple[str, ...]
    unit_label: str
    route: str


FORMAT_SPECS: tuple[FormatSpec, ...] = (
    FormatSpec("pdf", "PDF", (".pdf",), "页", "mineru"),
    FormatSpec("epub", "EPUB", (".epub",), "章", "ebook"),
    FormatSpec("mobi", "MOBI", (".mobi", ".azw", ".prc"), "册", "ebook"),
    FormatSpec("azw3", "AZW3", (".azw3",), "册", "ebook"),
    FormatSpec("fb2", "FB2", (".fb2",), "节", "ebook"),
    FormatSpec("docx", "DOCX", (".docx",), "页", "ebook"),
    FormatSpec("doc", "DOC", (".doc",), "册", "ebook"),
    FormatSpec("odt", "ODT", (".odt",), "册", "ebook"),
    FormatSpec("rtf", "RTF", (".rtf",), "册", "ebook"),
    FormatSpec("html", "HTML", (".html", ".htm", ".xhtml"), "册", "ebook"),
    FormatSpec("txt", "TXT", (".txt",), "章", "ebook"),
    FormatSpec("md", "MD", (".md", ".markdown"), "节", "ebook"),
    FormatSpec("pptx", "PPTX", (".pptx",), "页", "ebook"),
    FormatSpec("ppt", "PPT", (".ppt",), "页", "ebook"),
)

EXTENSION_TO_SPEC: dict[str, FormatSpec] = {
    ext: spec for spec in FORMAT_SPECS for ext in spec.extensions
}
ALL_EXTENSIONS: frozenset[str] = frozenset(EXTENSION_TO_SPEC)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular file")
        return hashlib.file_digest(handle, "sha256").hexdigest()


def pandoc_path() -> str | None:
    return shutil.which("pandoc")


def textutil_path() -> str | None:
    if sys.platform == "darwin" and Path("/usr/bin/textutil").is_file():
        return "/usr/bin/textutil"
    return None


def ebook_convert_path() -> str | None:
    found = shutil.which("ebook-convert")
    if found:
        return found
    mac_calibre = Path("/Applications/calibre.app/Contents/MacOS/ebook-convert")
    if mac_calibre.is_file() and os.access(mac_calibre, os.X_OK):
        return str(mac_calibre)
    return None


_SOFFICE_CACHE: str | None | bool = False


def soffice_path() -> str | None:
    global _SOFFICE_CACHE
    if _SOFFICE_CACHE is not False:
        return _SOFFICE_CACHE or None
    candidate = shutil.which("soffice") or shutil.which("libreoffice")
    if not candidate:
        _SOFFICE_CACHE = None
        return None
    try:
        probe = subprocess.run([candidate, "--version"], capture_output=True, timeout=5, check=False)
        _SOFFICE_CACHE = candidate if probe.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        _SOFFICE_CACHE = None
    return _SOFFICE_CACHE


def capabilities() -> dict:
    has_pandoc = bool(pandoc_path())
    has_calibre = bool(ebook_convert_path())
    has_soffice = bool(soffice_path())
    has_textutil = bool(textutil_path())
    enabled = {".pdf", ".txt", ".md", ".markdown", ".epub"}
    if has_pandoc:
        enabled.update({".fb2", ".docx", ".odt", ".html", ".htm", ".xhtml", ".pptx", ".mobi", ".azw", ".prc", ".rtf"})
        if has_textutil or has_soffice:
            enabled.add(".doc")
    if has_calibre:
        enabled.add(".azw3")
    if has_soffice:
        enabled.add(".ppt")
    ordered_exts = [ext for spec in FORMAT_SPECS for ext in spec.extensions if ext in enabled]
    formats = [
        {"id": spec.format_id, "label": spec.label, "extensions": [e for e in spec.extensions if e in enabled], "route": spec.route}
        for spec in FORMAT_SPECS
        if any(ext in enabled for ext in spec.extensions)
    ]
    return {
        "extensions": ordered_exts,
        "formats": formats,
        "tools": {
            "pandoc": has_pandoc,
            "textutil": has_textutil,
            "soffice": has_soffice,
            "ebook_convert": has_calibre,
        },
    }


def spec_for_name(name: str) -> FormatSpec | None:
    return EXTENSION_TO_SPEC.get(Path(name).suffix.lower())


def is_pdf_file(file: dict) -> bool:
    fmt = file.get("format")
    if isinstance(fmt, str):
        return fmt == "pdf"
    return Path(file.get("name", "")).suffix.lower() == ".pdf"


def format_label_for(name: str, fmt: str | None = None) -> str:
    if fmt:
        for spec in FORMAT_SPECS:
            if spec.format_id == fmt:
                return spec.label
    spec = spec_for_name(name)
    return spec.label if spec else Path(name).suffix.lstrip(".").upper() or "FILE"


def check_zip_safety(archive: ZipFile) -> None:
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ValueError("archive has too many entries")
    total_size = 0
    total_compressed = 0
    for info in infos:
        name = info.filename
        pure = PurePosixPath(name)
        if pure.is_absolute() or ".." in pure.parts or "\\" in name or "\x00" in name:
            raise ValueError(f"unsafe archive path: {name!r}")
        mode = stat.S_IFMT(info.external_attr >> 16) if info.create_system == 3 else 0
        if mode == stat.S_IFLNK:
            raise ValueError(f"archive contains symlink: {name!r}")
        total_size += max(0, info.file_size)
        total_compressed += max(0, info.compress_size)
        if total_size > MAX_ZIP_UNCOMPRESSED:
            raise ValueError("archive uncompressed size exceeds limit")
    if total_size > 10 * 1024 * 1024 and total_compressed > 0 and total_size / total_compressed > 200:
        raise ValueError("archive compression ratio exceeds safety threshold")


def _control_char_ratio(text: str) -> float:
    if not text:
        return 0.0
    sample = text[:65536]
    bad = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\t\n\r\f\v")
    return bad / len(sample)


def detect_and_decode_text(raw: bytes, *, hint_encoding: str | None = None) -> tuple[str, str]:
    if not raw:
        raise ValueError("empty text file")
    if len(raw) > MAX_TEXT_BYTES:
        raise ValueError("text file exceeds size limit")

    for bom, enc in (
        (b"\xef\xbb\xbf", "utf-8-sig"),
        (b"\xff\xfe\x00\x00", "utf-32-le"),
        (b"\x00\x00\xfe\xff", "utf-32-be"),
        (b"\xff\xfe", "utf-16-le"),
        (b"\xfe\xff", "utf-16-be"),
    ):
        if raw.startswith(bom):
            text = raw.decode(enc)
            if "\x00" in text or _control_char_ratio(text) > 0.02:
                raise ValueError("binary content in text file")
            return text, enc

    if b"\x00" in raw[:65536]:
        raise ValueError("binary NUL bytes detected")

    candidates: list[str] = []
    hint_norm = hint_encoding.lower().replace("-", "_") if hint_encoding else ""
    if hint_encoding and hint_norm not in {"cp1252", "windows_1252", "latin_1", "latin1", "iso_8859_1", "iso8859_1"}:
        if hint_norm in {"gb2312", "gbk", "x_gbk"}:
            candidates.append("gb18030")
        candidates.append(hint_encoding)
    candidates.append("utf-8")
    if charset_normalizer is not None:
        matches = charset_normalizer.from_bytes(raw[:262144])
        best = matches.best()
        if best is not None and best.encoding:
            gb_match = next(
                (m for m in matches if m.encoding.lower().replace("-", "_") == "gb18030"),
                None,
            )
            if (
                gb_match is not None
                and gb_match.chaos <= best.chaos + 0.001
                and gb_match.coherence >= best.coherence
            ):
                candidates.append("gb18030")
            candidates.append(best.encoding)
    if hint_encoding and hint_norm in {"cp1252", "windows_1252", "latin_1", "latin1", "iso_8859_1", "iso8859_1"}:
        candidates.append(hint_encoding)
    candidates.extend(["gb18030", "big5", "shift_jis", "euc_kr", "cp1252"])

    seen = set()
    for enc in candidates:
        norm = enc.lower().replace("-", "_")
        if norm in seen:
            continue
        seen.add(norm)
        try:
            text = raw.decode(enc, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue
        if "\x00" not in text and _control_char_ratio(text) <= 0.02:
            return text, enc
    raise ValueError("unable to decode text encoding safely")


def _epub_inspect(source: Path) -> tuple[int, dict]:
    try:
        with ZipFile(source) as epub:
            check_zip_safety(epub)
            names = set(epub.namelist())
            for info in epub.infolist():
                if info.flag_bits & 0x1:
                    raise APIError(400, "drm_protected", "这个 EPUB 文件已加密或包含 DRM 保护，无法转换。")
            if "META-INF/rights.xml" in names:
                raise APIError(400, "drm_protected", "这个 EPUB 文件包含 DRM 权限声明，无法转换。")
            if "META-INF/encryption.xml" in names:
                try:
                    enc_root = ET.fromstring(epub.read("META-INF/encryption.xml"))
                    for elem in enc_root.iter():
                        if elem.tag.endswith("EncryptionMethod"):
                            algo = elem.get("Algorithm", "")
                            if algo and algo not in ALLOWED_FONT_OBFUSCATION:
                                raise APIError(400, "drm_protected", "这个 EPUB 文件包含 DRM 加密内容，无法转换。")
                        elif elem.tag.endswith("CipherReference"):
                            uri = elem.get("URI", "")
                            if uri and PurePosixPath(uri).suffix.lower() not in FONT_SUFFIXES:
                                raise APIError(400, "drm_protected", "这个 EPUB 文件的正文受加密保护，无法转换。")
                except ET.ParseError:
                    raise APIError(400, "drm_protected", "无法验证这个 EPUB 的加密状态。")
            if "META-INF/container.xml" not in names:
                raise ValueError("missing META-INF/container.xml")
            container = ET.fromstring(epub.read("META-INF/container.xml"))
            rootfile = None
            for elem in container.iter():
                if elem.tag.endswith("rootfile") and elem.get("full-path"):
                    rootfile = elem.get("full-path")
                    break
            if not rootfile or rootfile not in names:
                raise ValueError("missing OPF rootfile")
            opf_root = ET.fromstring(epub.read(rootfile))
            spine_count = 0
            for elem in opf_root.iter():
                if elem.tag.endswith("itemref") and elem.get("idref"):
                    spine_count += 1
            if spine_count < 1:
                raise ValueError("empty EPUB spine")
            title = ""
            for elem in opf_root.iter():
                if elem.tag.endswith("title") and (elem.text or "").strip():
                    title = (elem.text or "").strip()
                    break
            return spine_count, {"title": title, "opf_path": rootfile}
    except APIError:
        raise
    except (BadZipFile, ET.ParseError, OSError, ValueError) as exc:
        raise APIError(400, "unreadable_epub", "无法读取这个 EPUB。请确认文件是未损坏且无 DRM 的 EPUB 电子书。") from exc


def _trim_mobi_trailing(record: bytes, extra_flags: int) -> bytes:
    if extra_flags == 0 or not record:
        return record
    end = len(record)
    # Multi-byte overlap bits are handled after higher trailing-data bits.
    for bit in range(1, 16):
        if not (extra_flags & (1 << bit)):
            continue
        size = 0
        shift = 0
        pos = end - 1
        while pos >= 0:
            byte = record[pos]
            pos -= 1
            size |= (byte & 0x7F) << shift
            shift += 7
            if byte & 0x80:
                break
        if size <= 0 or size > end:
            return record
        end -= size
    if extra_flags & 1:
        if end <= 0:
            return b""
        overlap = (record[end - 1] & 0x03) + 1
        end = max(0, end - overlap)
    return record[:end]


def _palmdoc_decompress(data: bytes, max_output: int) -> bytes:
    out = bytearray()
    i = 0
    length = len(data)
    while i < length:
        byte = data[i]
        i += 1
        if byte == 0:
            out.append(0)
        elif 1 <= byte <= 8:
            chunk = data[i:i + byte]
            out.extend(chunk)
            i += byte
        elif byte <= 0x7F:
            out.append(byte)
        elif byte <= 0xBF:
            if i >= length:
                break
            nxt = data[i]
            i += 1
            pair = (byte << 8) | nxt
            distance = (pair >> 3) & 0x07FF
            copy_len = (pair & 0x07) + 3
            if distance == 0 or distance > len(out):
                continue
            for _ in range(copy_len):
                out.append(out[-distance])
        else:
            out.append(0x20)
            out.append(byte ^ 0x80)
        if len(out) > max_output:
            raise ValueError("PalmDOC decompressed size exceeds limit")
    return bytes(out)


def _sniff_image_ext(raw: bytes) -> str | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if raw.startswith(b"BM"):
        return ".bmp"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return ".webp"
    head = raw[:512].lstrip()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in raw[:1024]):
        return ".svg"
    return None


def _parse_mobi_metadata(source: Path) -> dict:
    raw = source.read_bytes()
    if len(raw) < 78:
        raise ValueError("file too short for PalmDB")
    magic = raw[60:68]
    if magic not in (b"BOOKMOBI", b"TEXtREAd"):
        raise ValueError("unrecognized MOBI/PalmDOC signature")
    num_records = struct.unpack(">H", raw[76:78])[0]
    if num_records < 2 or 78 + num_records * 8 > len(raw):
        raise ValueError("invalid PalmDB record table")
    offsets = [struct.unpack(">I", raw[78 + idx * 8:82 + idx * 8])[0] for idx in range(num_records)]
    for idx in range(len(offsets)):
        if offsets[idx] > len(raw) or (idx > 0 and offsets[idx] < offsets[idx - 1]):
            raise ValueError("corrupt PalmDB record offsets")
    records = [raw[offsets[idx]:offsets[idx + 1] if idx + 1 < num_records else len(raw)] for idx in range(num_records)]
    rec0 = records[0]
    if len(rec0) < 16:
        raise ValueError("invalid PalmDOC header")
    compression, _, text_length, record_count, _record_size, encryption_type, _ = struct.unpack(">HHIHHHH", rec0[:16])
    if encryption_type != 0:
        raise APIError(400, "drm_protected", "这个电子书受 DRM 加密保护，无法直接转换。")
    info = {
        "magic": magic.decode("ascii"),
        "compression": compression,
        "text_length": text_length,
        "record_count": record_count,
        "records": records,
        "encoding": None,
        "first_image_index": None,
        "extra_flags": 0,
        "title": "",
    }
    if magic == b"BOOKMOBI" and len(rec0) >= 32 and rec0[16:20] == b"MOBI":
        header_len = struct.unpack(">I", rec0[20:24])[0]
        enc_id = struct.unpack(">I", rec0[28:32])[0]
        info["encoding"] = "utf-8" if enc_id == 65001 else "cp1252"
        if len(rec0) >= 92:
            name_off, name_len = struct.unpack(">II", rec0[84:92])
            if 0 < name_len < 4096 and name_off + name_len <= len(rec0):
                try:
                    info["title"] = rec0[name_off:name_off + name_len].decode(info["encoding"], errors="replace").strip("\x00 ")
                except LookupError:
                    pass
        if len(rec0) >= 112 and header_len >= 96:
            first_img = struct.unpack(">I", rec0[108:112])[0]
            if first_img != 0xFFFFFFFF:
                info["first_image_index"] = first_img
        if len(rec0) >= 244 and header_len >= 228:
            info["extra_flags"] = struct.unpack(">H", rec0[242:244])[0]
        if len(rec0) >= 132 and header_len >= 116:
            exth_flags = struct.unpack(">I", rec0[128:132])[0]
            if exth_flags & 0x40:
                exth_pos = 16 + header_len
                if exth_pos + 12 <= len(rec0) and rec0[exth_pos:exth_pos + 4] == b"EXTH":
                    count = struct.unpack(">I", rec0[exth_pos + 8:exth_pos + 12])[0]
                    cursor = exth_pos + 12
                    for _ in range(min(count, 512)):
                        if cursor + 8 > len(rec0):
                            break
                        rtype, rlen = struct.unpack(">II", rec0[cursor:cursor + 8])
                        if rlen < 8 or cursor + rlen > len(rec0):
                            break
                        if rtype == 503:
                            val = rec0[cursor + 8:cursor + rlen].decode(info["encoding"], errors="replace").strip()
                            if val:
                                info["title"] = val
                        cursor += rlen
    return info


def _mobi_inspect(source: Path, ext: str) -> tuple[int, dict]:
    try:
        info = _parse_mobi_metadata(source)
    except APIError:
        raise
    except (OSError, ValueError, struct.error) as exc:
        raise APIError(400, "unreadable_mobi", f"无法读取这个 {ext.lstrip('.').upper()} 文件，请确认文件未损坏。") from exc
    has_calibre = bool(ebook_convert_path())
    if info["compression"] not in (1, 2) or info["record_count"] < 1 or info["text_length"] < 1:
        if has_calibre:
            return 1, {"title": info.get("title", ""), "via": "calibre"}
        raise APIError(
            400,
            "unsupported_mobi_variant",
            f"这个 {ext.lstrip('.').upper()} 使用 HUFF/CDIC 或纯 KF8 格式，需要本机安装 Calibre (ebook-convert) 才能转换。",
        )
    if not pandoc_path() and not has_calibre:
        raise APIError(503, "pandoc_unavailable", "转换环境缺少 Pandoc。请使用已配置依赖的环境启动应用。")
    return 1, {"title": info.get("title", ""), "via": "palmdoc"}


def _fb2_inspect(source: Path) -> tuple[int, dict]:
    try:
        raw = source.read_bytes()
        hint = None
        if m := XML_ENCODING.match(raw[:256]):
            hint = m.group(1).decode("ascii", errors="ignore")
        text, _ = detect_and_decode_text(raw, hint_encoding=hint)
        root = ET.fromstring(text)
        if not root.tag.endswith("FictionBook"):
            raise ValueError("not a FictionBook root")
        sections = 0
        for body in root:
            if body.tag.endswith("body") and body.get("name") != "notes":
                sections += sum(1 for elem in body.iter() if elem.tag.endswith("section"))
        return max(1, sections), {"unit_label": "节" if sections >= 1 else "册"}
    except (OSError, ValueError, ET.ParseError) as exc:
        raise APIError(400, "unreadable_fb2", "无法读取这个 FB2 文件，请确认是有效的 FictionBook XML 电子书。") from exc


def _docx_inspect(source: Path) -> tuple[int, dict]:
    try:
        with ZipFile(source) as archive:
            check_zip_safety(archive)
            if "word/document.xml" not in archive.namelist():
                raise ValueError("missing word/document.xml")
            ET.fromstring(archive.read("word/document.xml"))
            pages = None
            if "docProps/app.xml" in archive.namelist():
                props = ET.fromstring(archive.read("docProps/app.xml"))
                val = int(next((e.text or "0" for e in props if e.tag.rsplit("}", 1)[-1] == "Pages"), "0"))
                if val > 0:
                    pages = val
        return (pages or 1), {"unit_label": "页" if pages else "册"}
    except (BadZipFile, ET.ParseError, OSError, ValueError) as exc:
        raise APIError(400, "unreadable_docx", "无法读取这个 DOCX 文件，请确认文件未损坏且未加密。") from exc


def _pptx_inspect(source: Path) -> tuple[int, dict]:
    try:
        with ZipFile(source) as archive:
            check_zip_safety(archive)
            names = archive.namelist()
            if "ppt/presentation.xml" not in names:
                raise ValueError("missing ppt/presentation.xml")
            slides = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
            if not slides:
                raise ValueError("no slides")
        return len(slides), {"unit_label": "页"}
    except (BadZipFile, OSError, ValueError) as exc:
        raise APIError(400, "unreadable_pptx", "无法读取这个 PPTX 文件，请确认文件未损坏且未加密。") from exc


def _odt_inspect(source: Path) -> tuple[int, dict]:
    try:
        with ZipFile(source) as archive:
            check_zip_safety(archive)
            if "content.xml" not in archive.namelist():
                raise ValueError("missing content.xml")
            ET.fromstring(archive.read("content.xml"))
        return 1, {"unit_label": "册"}
    except (BadZipFile, ET.ParseError, OSError, ValueError) as exc:
        raise APIError(400, "unreadable_odt", "无法读取这个 ODT 文件，请确认文件未损坏且未加密。") from exc


def _doc_inspect(source: Path) -> tuple[int, dict]:
    if not soffice_path() and not textutil_path():
        raise APIError(503, "doc_converter_unavailable", "当前环境缺少 LibreOffice 或 macOS textutil，无法转换 .doc 文件。")
    if not pandoc_path():
        raise APIError(503, "pandoc_unavailable", "转换环境缺少 Pandoc。")
    try:
        raw = source.read_bytes()
        if not raw:
            raise ValueError("empty doc")
        head = raw[:64].lstrip()
        if head.startswith((b"{\\rtf", b"<html", b"<!DOCTYPE", b"<!doctype", b"<?xml")):
            return 1, {"unit_label": "册"}
        if not raw.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise ValueError("not OLE2 doc")
        if textutil_path():
            probe = subprocess.run(
                [textutil_path(), "-info", str(source)],
                capture_output=True, timeout=15, check=False,
            )
            if probe.returncode != 0:
                raise ValueError("textutil failed")
        return 1, {"unit_label": "册"}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise APIError(400, "unreadable_doc", "无法读取这个 DOC 文件，请确认未加密或未损坏。") from exc


def _rtf_inspect(source: Path) -> tuple[int, dict]:
    if not pandoc_path():
        raise APIError(503, "pandoc_unavailable", "转换环境缺少 Pandoc。")
    try:
        raw = source.read_bytes()
        head = raw[:32].lstrip()
        if not head.startswith(b"{\\rtf"):
            raise ValueError("invalid RTF header")
        return 1, {"unit_label": "册"}
    except (OSError, ValueError) as exc:
        raise APIError(400, "unreadable_rtf", "无法读取这个 RTF 文件，请确认格式有效。") from exc


def _html_inspect(source: Path) -> tuple[int, dict]:
    if not pandoc_path():
        raise APIError(503, "pandoc_unavailable", "转换环境缺少 Pandoc。")
    try:
        raw = source.read_bytes()
        text, _ = detect_and_decode_text(raw)
        if not text.strip():
            raise ValueError("empty html")
        return 1, {"unit_label": "册"}
    except (OSError, ValueError) as exc:
        raise APIError(400, "unreadable_html", "无法读取这个 HTML 文件，请确认编码有效且内容不为空。") from exc


def _txt_inspect(source: Path) -> tuple[int, dict]:
    try:
        raw = source.read_bytes()
        text, _ = detect_and_decode_text(raw)
        if not text.strip():
            raise ValueError("empty txt")
        chapters = sum(1 for line in text.splitlines() if CHAPTER_LINE.match(line.strip()))
        return (chapters, {"unit_label": "章"}) if chapters >= 2 else (1, {"unit_label": "册"})
    except (OSError, ValueError) as exc:
        raise APIError(400, "unreadable_txt", "无法读取这个 TXT 文件，请确认文件是有效纯文本（UTF-8/GB18030/UTF-16）。") from exc


def _md_inspect(source: Path) -> tuple[int, dict]:
    try:
        raw = source.read_bytes()
        text, _ = detect_and_decode_text(raw)
        if not text.strip():
            raise ValueError("empty markdown")
        headings = sum(1 for line in text.splitlines() if re.match(r"^#{1,3}\s+\S", line))
        return (headings, {"unit_label": "节"}) if headings >= 2 else (1, {"unit_label": "册"})
    except (OSError, ValueError) as exc:
        raise APIError(400, "unreadable_markdown", "无法读取这个 Markdown 文件，请确认是有效的 UTF-8/GBK 文本且内容不为空。") from exc


def inspect_ebook(source: Path, filename: str) -> dict:
    spec = spec_for_name(filename)
    if spec is None or spec.format_id == "pdf":
        raise APIError(400, "unsupported_format", "暂不支持这个文件格式。")
    if spec.format_id == "ppt" and not soffice_path():
        raise APIError(400, "ppt_unavailable", "转换旧版 .ppt 需要本机安装可用的 LibreOffice。")
    if spec.format_id == "azw3" and not ebook_convert_path():
        raise APIError(400, "azw3_unavailable", "转换 .azw3 需要本机安装 Calibre (ebook-convert)。")
    if spec.format_id in {"docx", "pptx", "odt", "fb2"} and not pandoc_path():
        raise APIError(503, "pandoc_unavailable", "转换环境缺少 Pandoc。请使用已配置依赖的环境启动应用。")
    identity = file_identity(source)
    digest = sha256_file(source)
    ext = Path(filename).suffix.lower()
    if spec.format_id == "epub":
        units, meta = _epub_inspect(source)
    elif spec.format_id in {"mobi", "azw3"}:
        units, meta = _mobi_inspect(source, ext)
    elif spec.format_id == "fb2":
        units, meta = _fb2_inspect(source)
    elif spec.format_id == "docx":
        units, meta = _docx_inspect(source)
    elif spec.format_id == "pptx":
        units, meta = _pptx_inspect(source)
    elif spec.format_id == "odt":
        units, meta = _odt_inspect(source)
    elif spec.format_id == "doc":
        units, meta = _doc_inspect(source)
    elif spec.format_id == "rtf":
        units, meta = _rtf_inspect(source)
    elif spec.format_id == "html":
        units, meta = _html_inspect(source)
    elif spec.format_id == "txt":
        units, meta = _txt_inspect(source)
    elif spec.format_id == "md":
        units, meta = _md_inspect(source)
    elif spec.format_id == "ppt":
        units, meta = 1, {"unit_label": "页"}
    else:
        raise APIError(400, "unsupported_format", "暂不支持这个文件格式。")
    if file_identity(source) != identity:
        raise APIError(409, "source_changed", "读取文件时源文件发生变动，请重试。")
    return {
        "sha256": digest,
        "pages": units,
        "unit_label": meta.get("unit_label", spec.unit_label),
        "format": spec.format_id,
        "identity": identity,
    }


def _clean_asset_name(stem: str, suffix: str, used: set[str]) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+", "-", unicodedata.normalize("NFC", stem)).strip("-.")[:80] or "image"
    ext = suffix.lower()
    candidate = cleaned + ext
    idx = 2
    while candidate.casefold() in used:
        candidate = f"{cleaned}-{idx:02d}{ext}"
        idx += 1
    used.add(candidate.casefold())
    return candidate


def _save_asset_bytes(raw: bytes, stem: str, suffix: str | None, assets_dir: Path, by_hash: dict[str, str], used: set[str]) -> str | None:
    if not raw:
        return None
    ext = (suffix or "").lower()
    if ext not in IMAGE_TYPES:
        ext = _sniff_image_ext(raw) or ""
    if ext not in IMAGE_TYPES:
        return None
    digest = hashlib.sha256(raw).hexdigest()
    if digest in by_hash:
        return by_hash[digest]
    assets_dir.mkdir(parents=True, exist_ok=True)
    name = _clean_asset_name(stem, ext, used)
    (assets_dir / name).write_bytes(raw)
    rel = f"assets/{name}"
    by_hash[digest] = rel
    return rel


def _extract_data_uri_image(uri: str, assets_dir: Path, by_hash: dict[str, str], used: set[str], ordinal: int) -> str | None:
    match = DATA_IMAGE_URI.match(uri.strip())
    if not match:
        return None
    mime = match.group(1).lower()
    ext = IMAGE_MIME_TO_EXT.get(mime)
    if ext is None:
        return None
    payload = re.sub(r"\s+", "", match.group(2))
    if len(payload) > (MAX_DATA_IMAGE_BYTES * 4) // 3 + 16:
        return None
    try:
        raw = base64.b64decode(payload, validate=True)
    except (ValueError, TypeError):
        return None
    if len(raw) > MAX_DATA_IMAGE_BYTES:
        return None
    return _save_asset_bytes(raw, f"embedded-{ordinal:03d}", ext, assets_dir, by_hash, used)


def _resolve_epub_asset(
    epub: ZipFile,
    names: set[str],
    opf_dir: PurePosixPath,
    current_doc: str | None,
    href: str,
    work_dir: Path,
    ordinal: int,
) -> str | None:
    raw = unquote(href.strip().split("#", 1)[0])
    if not raw or raw.startswith(("http://", "https://", "data:")):
        return None
    candidates: list[str] = []
    if current_doc:
        base_dir = PurePosixPath(current_doc).parent.as_posix()
        joined = posixpath.normpath(posixpath.join("" if base_dir == "." else base_dir, raw))
        candidates.append(joined)
    if opf_dir.as_posix() != ".":
        candidates.append(posixpath.normpath(posixpath.join(opf_dir.as_posix(), raw)))
    candidates.append(posixpath.normpath(raw.lstrip("/")))
    chosen = next((item for item in candidates if item in names), None)
    if chosen is None:
        tail = "/" + raw.lstrip("./")
        matches = [name for name in names if name == raw.lstrip("./") or name.endswith(tail)]
        if len(matches) == 1:
            chosen = matches[0]
    if chosen is None:
        return None
    try:
        data = epub.read(chosen)
    except (KeyError, OSError, BadZipFile):
        return None
    suffix = PurePosixPath(chosen).suffix.lower()
    if suffix not in IMAGE_TYPES:
        suffix = _sniff_image_ext(data) or ""
    if suffix not in IMAGE_TYPES:
        return None
    media_dir = work_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    rel = f"media/epub_svg_{ordinal:04d}{suffix}"
    (work_dir / rel).write_bytes(data)
    return rel


def _extracted_image_file(work_dir: Path, href: str) -> Path | None:
    candidate = work_dir / href
    resolved = candidate.resolve()
    if resolved.is_relative_to(work_dir.resolve()) and not candidate.is_symlink() and candidate.is_file():
        return candidate
    return None


def _discard_redundant_epub_cover(blocks: list, cover_refs: set[str], work_dir: Path) -> list:
    # Pandoc can prepend a bare image for an invalid legacy OPF cover reference.
    # Discard it only if the EPUB also supplied an explicitly marked, extracted cover.
    if not blocks or not cover_refs:
        return blocks
    first = blocks[0]
    inlines = first.get("c", [])
    if first.get("t") != "Para" or len(inlines) != 1 or inlines[0].get("t") != "Image":
        return blocks
    attr, alt, (href, title) = inlines[0]["c"]
    if attr != ["", [], []] or alt or title or unquote(href) not in cover_refs:
        return blocks
    if _extracted_image_file(work_dir, unquote(href)):
        return blocks

    def has_extracted_cover(node) -> bool:
        if isinstance(node, list):
            return any(has_extracted_cover(item) for item in node)
        if not isinstance(node, dict):
            return False
        if node.get("t") == "Image":
            (_, _, attrs), _, (src, _) = node["c"]
            src = unquote(src)
            if ["role", "doc-cover"] in attrs and src.startswith("media/"):
                candidate = _extracted_image_file(work_dir, src)
                return candidate is not None and candidate.stat().st_size > 0
            return False
        return has_extracted_cover(node.get("c"))

    return blocks[1:] if has_extracted_cover(blocks[1:]) else blocks


def _missing_epub_manifest_images(package: ET.Element, opf_path: str, names: set[str]) -> dict[str, str]:
    missing = {}
    for item in package.findall("{http://www.idpf.org/2007/opf}manifest/{http://www.idpf.org/2007/opf}item"):
        if not item.get("media-type", "").startswith("image/"):
            continue
        raw = unquote(re.split(r"[?#]", item.get("href", ""), maxsplit=1)[0])
        if raw and not raw.startswith("/") and ":" not in raw:
            href = posixpath.normpath(raw)
            member = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), href))
            if member not in names:
                missing[href] = member
    return missing


def restores_missing_epub_images(original: Path, repaired: Path) -> bool:
    """Verify an additive source repair before linking its passing conversion to an old record."""
    _, meta = _epub_inspect(original)
    opf_path = meta["opf_path"]
    with ZipFile(original) as before, ZipFile(repaired) as after:
        check_zip_safety(after)
        originals = set(before.namelist())
        updated = set(after.namelist())
        if len(originals) != len(before.infolist()) or len(updated) != len(after.infolist()):
            return False
        missing = _missing_epub_manifest_images(ET.fromstring(before.read(opf_path)), opf_path, originals)
        additions = updated - originals
        if not additions or additions != set(missing.values()) or not originals <= updated:
            return False
        for name in additions:
            with after.open(name) as image_file:
                if _sniff_image_ext(image_file.read(4096)) is None:
                    return False
        for name in originals:
            first, second = before.getinfo(name), after.getinfo(name)
            if (first.file_size, first.CRC) != (second.file_size, second.CRC):
                return False
            with before.open(first) as left, after.open(second) as right:
                while chunk := left.read(1024**2):
                    if chunk != right.read(len(chunk)):
                        return False
        return True


def _preclean_epub_blocks(blocks: list, epub_source: Path, opf_path: str, work_dir: Path) -> tuple[list, set[str]]:
    opf_dir = PurePosixPath(opf_path).parent
    with ZipFile(epub_source) as epub:
        names = set(epub.namelist())
        package = ET.fromstring(epub.read(opf_path))
        ns = {"opf": "http://www.idpf.org/2007/opf"}
        cover_refs = {
            unquote(content)
            for meta in package.findall("opf:metadata/opf:meta[@name='cover']", ns)
            if (content := meta.get("content", "").strip())
        }
        missing_images = set(_missing_epub_manifest_images(package, opf_path, names))
        blocks = _discard_redundant_epub_cover(blocks, cover_refs, work_dir)
        state = {"doc": None, "ordinal": 0}

        def maybe_update_doc(inlines: list) -> None:
            for node in inlines:
                if isinstance(node, dict) and node.get("t") == "Span":
                    ident = node.get("c", [["", [], []], []])[0][0]
                    if isinstance(ident, str) and ident:
                        norm = ident.lstrip("/")
                        if norm in names:
                            state["doc"] = norm
                        elif opf_dir.as_posix() != "." and posixpath.normpath(posixpath.join(opf_dir.as_posix(), norm)) in names:
                            state["doc"] = posixpath.normpath(posixpath.join(opf_dir.as_posix(), norm))
                        else:
                            matches = [n for n in names if n == norm or n.endswith("/" + norm)]
                            if len(matches) == 1:
                                state["doc"] = matches[0]

        def rewrite_inlines(inlines: list) -> tuple[list, bool]:
            out = []
            replaced = False
            for node in inlines:
                if not isinstance(node, dict):
                    continue
                if node.get("t") == "RawInline" and node.get("c", [""])[0] == "html":
                    raw_html = node["c"][1]
                    if m := SVG_IMAGE_HREF.search(raw_html):
                        href = m.group(1) or m.group(2) or m.group(3) or ""
                        state["ordinal"] += 1
                        rel = _resolve_epub_asset(epub, names, opf_dir, state["doc"], href, work_dir, state["ordinal"])
                        if rel:
                            out.append({"t": "Image", "c": [["", [], []], [{"t": "Str", "c": "插图"}], [rel, ""]]})
                            replaced = True
                            continue
                    if replaced and re.fullmatch(r"\s*</image>\s*", raw_html, re.IGNORECASE):
                        continue
                out.append(node)
            return out, replaced

        def walk(items: list) -> list:
            out = []
            in_image_svg = False
            for block in items:
                if not isinstance(block, dict):
                    continue
                btype = block.get("t")
                if btype == "Div":
                    attr, inner = block.get("c", [["", [], []], []])
                    out.append({"t": "Div", "c": [attr, walk(inner)]})
                    continue
                if btype in ("Para", "Plain"):
                    inlines = block.get("c", [])
                    maybe_update_doc(inlines)
                    new_inlines, replaced = rewrite_inlines(inlines)
                    if replaced and out and out[-1].get("t") == "RawBlock" and out[-1].get("c", [""])[0] == "html":
                        prev_html = out[-1]["c"][1].strip()
                        if re.fullmatch(r"<svg\b[^>]*>", prev_html, re.IGNORECASE):
                            out.pop()
                            in_image_svg = True
                    if new_inlines:
                        out.append({"t": btype, "c": new_inlines})
                    continue
                if btype == "RawBlock" and block.get("c", [""])[0] == "html":
                    raw_html = block["c"][1].strip()
                    if in_image_svg and re.fullmatch(r"</svg>", raw_html, re.IGNORECASE):
                        in_image_svg = False
                        continue
                    if re.search(r"<svg\b", raw_html, re.IGNORECASE) and not re.search(r"<(?:path|rect|circle|ellipse|polygon|polyline|line|text)\b", raw_html, re.IGNORECASE):
                        if m := SVG_IMAGE_HREF.search(raw_html):
                            href = m.group(1) or m.group(2) or m.group(3) or ""
                            state["ordinal"] += 1
                            rel = _resolve_epub_asset(epub, names, opf_dir, state["doc"], href, work_dir, state["ordinal"])
                            if rel:
                                out.append({"t": "Para", "c": [{"t": "Image", "c": [["", [], []], [{"t": "Str", "c": "插图"}], [rel, ""]]}]})
                                continue
                in_image_svg = False
                out.append(block)
            return out

        return walk(blocks), missing_images


def _walk_clean_blocks(blocks: list, work_dir: Path, assets_dir: Path, by_hash: dict[str, str], used: set[str], review: list[str], state: dict) -> list:
    cleaned = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("t")
        if btype == "Div":
            inner = block.get("c", [[], []])[1]
            cleaned.extend(_walk_clean_blocks(inner, work_dir, assets_dir, by_hash, used, review, state))
            continue
        if btype == "Figure":
            # Pandoc 3 Figure JSON: [attr, [short_caption, caption_blocks], content_blocks]
            c = block.get("c", [])
            if len(c) == 3:
                _, caption, content_blocks = c
                cleaned.extend(_walk_clean_blocks(content_blocks, work_dir, assets_dir, by_hash, used, review, state))
                if isinstance(caption, list) and len(caption) == 2 and isinstance(caption[1], list):
                    cleaned.extend(_walk_clean_blocks(caption[1], work_dir, assets_dir, by_hash, used, review, state))
            continue
        if btype == "LineBlock":
            lines = [_walk_clean_inlines(line, work_dir, assets_dir, by_hash, used, review, state) for line in block.get("c", [])]
            lines = [line for line in lines if line]
            if lines:
                cleaned.append({"t": "LineBlock", "c": lines})
            continue
        if btype in ("Para", "Plain"):
            inlines = _walk_clean_inlines(block.get("c", []), work_dir, assets_dir, by_hash, used, review, state)
            if state.get("epub"):
                start = 0
                for inline in inlines:
                    if inline.get("t") in ("Space", "SoftBreak"):
                        # Flattening EPUB spans can expose whitespace that shifts
                        # the GFM list marker's content indentation.
                        start += 1
                    elif inline.get("t") == "RawInline" and inline["c"][0] == "html" and re.fullmatch(
                        r"\s*<!--(?:(?!-->).)*-->\s*", inline["c"][1], re.DOTALL,
                    ):
                        # A leading HTML comment makes GFM skip inline Markdown
                        # on the same line, including images.
                        cleaned.append({"t": "RawBlock", "c": inline["c"]})
                        start += 1
                    else:
                        break
                inlines = inlines[start:]
            if inlines:
                cleaned.append({"t": btype, "c": inlines})
            continue
        if btype == "Header":
            level, attr, inlines = block["c"]
            inlines = _walk_clean_inlines(inlines, work_dir, assets_dir, by_hash, used, review, state)
            if inlines:
                cleaned.append({"t": "Header", "c": [level, ["", [], []], inlines]})
            continue
        if btype == "BlockQuote":
            inner = _walk_clean_blocks(block.get("c", []), work_dir, assets_dir, by_hash, used, review, state)
            if inner:
                cleaned.append({"t": "BlockQuote", "c": inner})
            continue
        if btype == "BulletList":
            items = [_walk_clean_blocks(item, work_dir, assets_dir, by_hash, used, review, state) for item in block.get("c", [])]
            cleaned.append({"t": "BulletList", "c": items})
            continue
        if btype == "OrderedList":
            attrs, items = block["c"]
            items = [_walk_clean_blocks(item, work_dir, assets_dir, by_hash, used, review, state) for item in items]
            cleaned.append({"t": "OrderedList", "c": [attrs, items]})
            continue
        if btype == "DefinitionList":
            items = []
            for term, defs in block.get("c", []):
                t_clean = _walk_clean_inlines(term, work_dir, assets_dir, by_hash, used, review, state)
                d_clean = [_walk_clean_blocks(d, work_dir, assets_dir, by_hash, used, review, state) for d in defs]
                items.append([t_clean, d_clean])
            cleaned.append({"t": "DefinitionList", "c": items})
            continue
        if btype == "Table":
            cleaned.append(_clean_table(block, work_dir, assets_dir, by_hash, used, review, state))
            continue
        if btype == "RawBlock" and block.get("c", [""])[0] == "html":
            raw_html = block["c"][1].strip()
            if re.fullmatch(r"(?:<(?:span|div|a|p)[^>]*>\s*</(?:span|div|a|p)>|<a\s+[^>]*></a>)", raw_html, re.IGNORECASE):
                continue
        cleaned.append(block)
    return cleaned


def _inline_epub_cell_math(node: object) -> None:
    if isinstance(node, list):
        for child in node:
            _inline_epub_cell_math(child)
    elif isinstance(node, dict):
        kind = node.get("t")
        if kind == "Math":
            mode, tex = node["c"]
            # Pandoc writes display math as a multiline fence in GFM, which
            # can break the table row and consume subsequent Markdown.
            if mode["t"] == "DisplayMath" and "\n" not in tex and "\r" not in tex:
                node["c"] = [{"t": "InlineMath"}, tex]
        elif kind not in {"Note", "Table"}:
            _inline_epub_cell_math(node.get("c"))


def _clean_table(block: dict, work_dir: Path, assets_dir: Path, by_hash: dict[str, str], used: set[str], review: list[str], state: dict) -> dict:
    # Pandoc Table JSON: [attr, caption, colspecs, head, bodies, foot]
    c = block.get("c", [])
    if len(c) != 6:
        return block
    attr, caption, colspecs, head, bodies, foot = c
    if isinstance(caption, list) and len(caption) == 2 and isinstance(caption[1], list):
        caption = [caption[0], _walk_clean_blocks(caption[1], work_dir, assets_dir, by_hash, used, review, state)]
    def clean_rows(rows):
        out_rows = []
        for r_attr, cells in rows:
            out_cells = []
            for c_attr, align, rspan, cspan, cblocks in cells:
                blocks = _walk_clean_blocks(cblocks, work_dir, assets_dir, by_hash, used, review, state)
                if state.get("epub"):
                    _inline_epub_cell_math(blocks)
                out_cells.append([c_attr, align, rspan, cspan, blocks])
            out_rows.append([r_attr, out_cells])
        return out_rows
    new_head = [head[0], clean_rows(head[1])]
    new_bodies = [[b[0], b[1], clean_rows(b[2]), clean_rows(b[3])] for b in bodies]
    new_foot = [foot[0], clean_rows(foot[1])]
    return {"t": "Table", "c": [attr, caption, colspecs, new_head, new_bodies, new_foot]}


def _walk_clean_inlines(inlines: list, work_dir: Path, assets_dir: Path, by_hash: dict[str, str], used: set[str], review: list[str], state: dict) -> list:
    out = []
    for node in inlines:
        if not isinstance(node, dict):
            continue
        ntype = node.get("t")
        if ntype == "Span":
            inner = _walk_clean_inlines(node["c"][1], work_dir, assets_dir, by_hash, used, review, state)
            out.extend(inner)
            continue
        if ntype in ("Emph", "Strong", "Strikeout", "Superscript", "Subscript", "SmallCaps", "Underline"):
            inner = _walk_clean_inlines(node["c"], work_dir, assets_dir, by_hash, used, review, state)
            if inner:
                out.append({"t": ntype, "c": inner})
            continue
        if ntype == "Quoted":
            qtype, inner = node["c"]
            out.append({"t": "Quoted", "c": [qtype, _walk_clean_inlines(inner, work_dir, assets_dir, by_hash, used, review, state)]})
            continue
        if ntype == "Link":
            _attr, label, target = node["c"]
            clean_label = _walk_clean_inlines(label, work_dir, assets_dir, by_hash, used, review, state)
            href = target[0] if isinstance(target, list) and target else ""
            if href.startswith("#"):
                out.extend(clean_label)
            else:
                out.append({"t": "Link", "c": [["", [], []], clean_label, [href, ""]]})
            continue
        if ntype == "Note":
            out.append({"t": "Note", "c": _walk_clean_blocks(node["c"], work_dir, assets_dir, by_hash, used, review, state)})
            continue
        if ntype == "RawInline" and node.get("c", [""])[0] == "html":
            raw_html = node["c"][1].strip()
            if re.fullmatch(r"<a\s+[^>]*/?>(?:</a>)?|<span\s+[^>]*/?>(?:</span>)?", raw_html, re.IGNORECASE):
                continue
        if ntype == "Image":
            _attr, alt, target = node["c"]
            raw_src = unquote((target[0] if isinstance(target, list) and target else "").strip())
            clean_alt = _walk_clean_inlines(alt, work_dir, assets_dir, by_hash, used, review, state)
            resolved_rel = None
            if raw_src.startswith("data:image/"):
                state["ordinal"] += 1
                resolved_rel = _extract_data_uri_image(raw_src, assets_dir, by_hash, used, state["ordinal"])
            elif raw_src.startswith(("http://", "https://")):
                # Do not fetch remote images; keep text note rather than broken local link.
                review.append(f"正文包含外部图片链接（{raw_src}），离线转换未抓取外链图片")
                out.append({"t": "Str", "c": "[外部图片]"})
                continue
            elif raw_src and (candidate := _extracted_image_file(work_dir, raw_src)):
                img_bytes = candidate.read_bytes()
                resolved_rel = _save_asset_bytes(img_bytes, candidate.stem, candidate.suffix, assets_dir, by_hash, used)
            if resolved_rel:
                out.append({"t": "Image", "c": [["", [], []], clean_alt, [resolved_rel, ""]]})
            else:
                if posixpath.normpath(raw_src) in state.get("missing_epub_images", ()):
                    review.append(f"EPUB 源文件缺少清单声明的图片（{raw_src}），请补齐原始 EPUB 后再转换")
                else:
                    review.append(f"正文包含无法解析的图片引用（{raw_src or 'empty'}）")
                if clean_alt:
                    out.extend(clean_alt)
                else:
                    out.append({"t": "Str", "c": "[图片]"})
            continue
        out.append(node)
    return out


def _run_pandoc(args: list[str], *, cwd: Path, stdin_bytes: bytes | None = None, timeout: int = 300) -> bytes:
    pandoc = pandoc_path()
    if not pandoc:
        raise RuntimeError("Pandoc is required but not installed")
    proc = subprocess.run(
        [pandoc, "--sandbox", *args],
        cwd=cwd,
        input=stdin_bytes,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode(errors="replace").strip()[-2000:]
        raise RuntimeError(f"Pandoc exited with {proc.returncode}: {err}")
    return proc.stdout


def _has_h1(markdown: str) -> bool:
    for line in markdown.splitlines():
        if re.match(r"^#\s+\S", line):
            return True
    return False


def _repack_epub_for_pandoc(source: Path, target: Path) -> None:
    # A seekable ZIP writes sizes into local headers and needs no data descriptors.
    with ZipFile(source) as original, ZipFile(target, "x", compression=ZIP_DEFLATED) as repacked:
        check_zip_safety(original)
        entries = original.infolist()
        if len({entry.filename for entry in entries}) != len(entries):
            raise ValueError("EPUB contains duplicate ZIP entry names")
        repacked.writestr("mimetype", original.read("mimetype"), compress_type=ZIP_STORED)
        for entry in entries:
            if entry.filename == "mimetype" or entry.is_dir():
                continue
            with original.open(entry) as content, repacked.open(entry.filename, "w") as output:
                shutil.copyfileobj(content, output)


def _convert_via_pandoc_ast(
    input_path: Path,
    from_fmt: str,
    reader_dir: Path,
    work_dir: Path,
    *,
    title: str = "",
    epub_opf_path: str | None = None,
) -> tuple[str, list[str]]:
    input_path = input_path.resolve()
    assets_dir = reader_dir / "assets"
    args = ["--from=" + from_fmt, "--to=json", "--extract-media=media"]
    try:
        ast_bytes = _run_pandoc([*args, str(input_path)], cwd=work_dir)
    except RuntimeError as exc:
        if from_fmt != "epub" or "getCompressedData can't find data descriptor signature" not in str(exc):
            raise
        repacked = work_dir / "repacked.epub"
        try:
            _repack_epub_for_pandoc(input_path, repacked)
        except (BadZipFile, KeyError, OSError, ValueError) as error:
            raise RuntimeError(f"{exc}. EPUB repack failed: {error}") from error
        shutil.rmtree(work_dir / "media", ignore_errors=True)
        ast_bytes = _run_pandoc([*args, str(repacked)], cwd=work_dir)
    ast = json.loads(ast_bytes)
    by_hash: dict[str, str] = {}
    used: set[str] = set()
    review: list[str] = []
    state = {"ordinal": 0, "epub": from_fmt == "epub"}
    blocks = ast.get("blocks", [])
    if from_fmt == "epub" and epub_opf_path:
        blocks, state["missing_epub_images"] = _preclean_epub_blocks(blocks, input_path, epub_opf_path, work_dir)
    cleaned_blocks = _walk_clean_blocks(blocks, work_dir, assets_dir, by_hash, used, review, state)
    normalized_blocks, icon_report = normalize_pandoc_ast_inline_icons(cleaned_blocks, reader_dir)
    ast["blocks"] = normalized_blocks
    (work_dir / "inline-icon-normalization.json").write_text(
        json.dumps(icon_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_bytes = _run_pandoc(
        ["--from=json", "--to=gfm+tex_math_dollars", "--wrap=none"],
        cwd=work_dir,
        stdin_bytes=json.dumps(ast, ensure_ascii=False).encode("utf-8"),
    )
    markdown = md_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    if title and markdown and not _has_h1(markdown):
        markdown = f"# {title}\n\n{markdown}"
    if markdown:
        markdown += "\n"
    return markdown, list(dict.fromkeys(review))


def _load_native_epub_module():
    import importlib.util
    script = ROOT / "skills" / "native-epub-to-markdown" / "scripts" / "epub_to_markdown.py"
    spec = importlib.util.spec_from_file_location("_native_epub_to_markdown", script)
    if spec is None or spec.loader is None:
        raise RuntimeError("native epub script unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _convert_epub(source: Path, reader_dir: Path, work_dir: Path, stem: str) -> tuple[str, list[str], str]:
    _, meta = _epub_inspect(source)
    title = meta.get("title", "") or stem
    pandoc_error = None
    if pandoc_path():
        try:
            markdown, review = _convert_via_pandoc_ast(
                source, "epub", reader_dir, work_dir, title=title, epub_opf_path=meta.get("opf_path"),
            )
            if markdown.strip():
                return markdown, review, "pandoc-epub"
        except (RuntimeError, ValueError, json.JSONDecodeError) as exc:
            pandoc_error = str(exc)
            shutil.rmtree(reader_dir / "assets", ignore_errors=True)
            shutil.rmtree(work_dir / "media", ignore_errors=True)
    try:
        native = _load_native_epub_module()
        fb_dir = work_dir / "native_epub"
        native.convert_epub(source, fb_dir, overwrite=True)
        md_text = (fb_dir / "index.md").read_text(encoding="utf-8")
        src_assets = fb_dir / "assets"
        if src_assets.is_dir():
            dst_assets = reader_dir / "assets"
            dst_assets.mkdir(parents=True, exist_ok=True)
            for asset in src_assets.iterdir():
                if asset.is_file() and asset.suffix.lower() in IMAGE_TYPES:
                    shutil.copy2(asset, dst_assets / asset.name)
        review = []
        if pandoc_error:
            review.append("Pandoc 解析异常，已回退使用本地原生 EPUB 解包脚本，建议核对复杂排版")
        return md_text, review, "native-epub-fallback"
    except Exception as exc:
        if pandoc_error:
            raise RuntimeError(f"Pandoc ({pandoc_error}) and native EPUB fallback ({exc}) both failed") from exc
        raise


def _convert_mobi(source: Path, reader_dir: Path, work_dir: Path, stem: str) -> tuple[str, list[str], str]:
    calibre = ebook_convert_path()
    info = _parse_mobi_metadata(source)
    if info["compression"] not in (1, 2) or info["record_count"] < 1 or info["text_length"] < 1:
        if not calibre:
            raise RuntimeError("HUFF/CDIC or KF8-only file requires Calibre ebook-convert")
        intermediate = work_dir / "converted.epub"
        proc = subprocess.run([calibre, str(source), str(intermediate)], capture_output=True, text=True, timeout=300, check=False)
        if proc.returncode != 0 or not intermediate.is_file():
            raise RuntimeError(f"Calibre ebook-convert failed: {proc.stderr[-1500:]}")
        md, review, _ = _convert_epub(intermediate, reader_dir, work_dir / "epub_work", stem)
        return md, review, "calibre-epub"

    records = info["records"]
    max_chunk_out = max(info["text_length"] * 2, 128 * 1024 * 1024)
    chunks: list[bytes] = []
    total_decompressed = 0
    for rec in records[1:1 + info["record_count"]]:
        trimmed = _trim_mobi_trailing(rec, info["extra_flags"])
        if info["compression"] == 1:
            part = trimmed
        else:
            part = _palmdoc_decompress(trimmed, max_chunk_out - total_decompressed)
        total_decompressed += len(part)
        chunks.append(part)
    raw_bytes = b"".join(chunks)[:info["text_length"]] if info["text_length"] else b"".join(chunks)
    if info["magic"] == "TEXtREAd":
        text, _ = detect_and_decode_text(raw_bytes)
        return _normalize_txt_markdown(text, info.get("title") or stem), [], "palmdoc-text"

    if info["encoding"] == "utf-8":
        try:
            html_text = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            html_text, _ = detect_and_decode_text(raw_bytes)
    else:
        html_text, _ = detect_and_decode_text(raw_bytes, hint_encoding=info["encoding"])

    media_dir = work_dir / "media"
    image_map: dict[int, str] = {}
    first_img = info.get("first_image_index")
    if isinstance(first_img, int) and 0 < first_img < len(records):
        media_dir.mkdir(parents=True, exist_ok=True)
        for offset, rec in enumerate(records[first_img:], start=1):
            ext = _sniff_image_ext(rec)
            if ext is None:
                continue
            rel = f"media/mobi_{offset:05d}{ext}"
            (work_dir / rel).write_bytes(rec)
            image_map[offset] = rel

    def replace_recindex(match: re.Match) -> str:
        prefix = match.group(1)
        idx_str = match.group(2) or match.group(3) or match.group(4) or "0"
        rec_num = int(idx_str)
        target = image_map.get(rec_num)
        if not target:
            return match.group(0)
        return f'{prefix}src="{target}"'

    html_text = MOBI_RECINDEX.sub(replace_recindex, html_text)
    html_path = work_dir / "mobi.html"
    html_path.write_text(html_text, encoding="utf-8")
    title = info.get("title") or stem
    markdown, review = _convert_via_pandoc_ast(html_path, "html", reader_dir, work_dir, title=title)
    return markdown, review, "palmdoc-mobi"


def _convert_fb2(source: Path, reader_dir: Path, work_dir: Path, stem: str) -> tuple[str, list[str], str]:
    raw = source.read_bytes()
    hint = None
    if m := XML_ENCODING.match(raw[:256]):
        hint = m.group(1).decode("ascii", errors="ignore")
    text, _ = detect_and_decode_text(raw, hint_encoding=hint)
    # Normalize XML encoding declaration to UTF-8 for Pandoc.
    text = re.sub(r"^<\?xml[^>]*\?>", '<?xml version="1.0" encoding="utf-8"?>', text, count=1)
    utf8_fb2 = work_dir / "book.fb2"
    utf8_fb2.write_text(text, encoding="utf-8")
    markdown, review = _convert_via_pandoc_ast(utf8_fb2, "fb2", reader_dir, work_dir, title=stem)
    return markdown, review, "pandoc-fb2"


def _convert_docx_package(source: Path, reader_dir: Path, work_dir: Path, source_sha256: str) -> tuple[str, dict, str]:
    pandoc = pandoc_path()
    if not pandoc:
        raise RuntimeError("Pandoc is required for DOCX conversion")
    docx_pkg = work_dir / "docx_pkg"
    report = execute_docx(source, docx_pkg, pandoc, source_sha256)
    md_text = (docx_pkg / "index.md").read_text(encoding="utf-8")
    src_assets = docx_pkg / "assets"
    if src_assets.is_dir():
        dst_assets = reader_dir / "assets"
        dst_assets.mkdir(parents=True, exist_ok=True)
        for asset in src_assets.iterdir():
            if asset.is_file():
                shutil.copy2(asset, dst_assets / asset.name)
    return md_text, report, "workflow-a-docx"


def _convert_doc(source: Path, reader_dir: Path, work_dir: Path, stem: str) -> tuple[str, list[str], str]:
    raw = source.read_bytes()
    head = raw[:64].lstrip()
    if head.startswith(b"{\rtf"):
        return _convert_rtf(source, reader_dir, work_dir, stem)
    if head.startswith((b"<html", b"<!DOCTYPE", b"<!doctype")):
        return _convert_html(source, reader_dir, work_dir, stem)
    converted_docx = work_dir / (stem + ".docx")
    if soffice := soffice_path():
        profile = work_dir / "lo_profile"
        proc = subprocess.run(
            [soffice, "--headless", f"-env:UserInstallation={profile.as_uri()}", "--convert-to", "docx", "--outdir", str(work_dir), str(source)],
            capture_output=True, text=True, timeout=180, check=False,
        )
        # soffice names output after source.stem
        produced = work_dir / f"{source.stem}.docx"
        if proc.returncode == 0 and produced.is_file():
            markdown, review = _convert_via_pandoc_ast(produced, "docx", reader_dir, work_dir, title=stem)
            return markdown, review, "libreoffice-doc-docx"
    if textutil := textutil_path():
        proc = subprocess.run(
            [textutil, "-convert", "docx", "-output", str(converted_docx), str(source)],
            capture_output=True, text=True, timeout=120, check=False,
        )
        if proc.returncode == 0 and converted_docx.is_file():
            markdown, review = _convert_via_pandoc_ast(converted_docx, "docx", reader_dir, work_dir, title=stem)
            return markdown, review, "textutil-doc-docx"
    raise RuntimeError("Unable to convert .doc file")


def _convert_rtf(source: Path, reader_dir: Path, work_dir: Path, stem: str) -> tuple[str, list[str], str]:
    if textutil := textutil_path():
        converted_docx = work_dir / "rtf.docx"
        proc = subprocess.run(
            [textutil, "-convert", "docx", "-output", str(converted_docx), str(source)],
            capture_output=True, text=True, timeout=120, check=False,
        )
        if proc.returncode == 0 and converted_docx.is_file():
            markdown, review = _convert_via_pandoc_ast(converted_docx, "docx", reader_dir, work_dir, title=stem)
            if markdown.strip():
                return markdown, review, "textutil-rtf-docx"
    markdown, review = _convert_via_pandoc_ast(source, "rtf", reader_dir, work_dir, title=stem)
    return markdown, review, "pandoc-rtf"


def _convert_html(source: Path, reader_dir: Path, work_dir: Path, stem: str) -> tuple[str, list[str], str]:
    raw = source.read_bytes()
    hint = None
    if m := re.search(br'''charset\s*=\s*["']?([A-Za-z0-9._-]+)''', raw[:4096], re.IGNORECASE):
        hint = m.group(1).decode("ascii", errors="ignore")
    text, _ = detect_and_decode_text(raw, hint_encoding=hint)
    # Strip legacy charset meta so Pandoc always treats the UTF-8 file as UTF-8.
    text = re.sub(r"<meta[^>]*charset[^>]*>", "", text, flags=re.IGNORECASE)
    utf8_html = work_dir / "input.html"
    utf8_html.write_text(text, encoding="utf-8")
    markdown, review = _convert_via_pandoc_ast(utf8_html, "html", reader_dir, work_dir, title=stem)
    return markdown, review, "pandoc-html"


def _convert_pptx_or_ppt(source: Path, format_id: str, reader_dir: Path, work_dir: Path, stem: str) -> tuple[str, list[str], str]:
    target = source
    adapter = "pandoc-pptx"
    if format_id == "ppt":
        soffice = soffice_path()
        if not soffice:
            raise RuntimeError("LibreOffice is required for legacy .ppt files")
        profile = work_dir / "lo_profile"
        proc = subprocess.run(
            [soffice, "--headless", f"-env:UserInstallation={profile.as_uri()}", "--convert-to", "pptx", "--outdir", str(work_dir), str(source)],
            capture_output=True, text=True, timeout=180, check=False,
        )
        produced = work_dir / f"{source.stem}.pptx"
        if proc.returncode != 0 or not produced.is_file():
            raise RuntimeError(f"LibreOffice PPT conversion failed: {proc.stderr[-1500:]}")
        target = produced
        adapter = "libreoffice-ppt-pptx"
    markdown, review = _convert_via_pandoc_ast(target, "pptx", reader_dir, work_dir, title=stem)
    return markdown, review, adapter


def _normalize_txt_markdown(text: str, stem: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.splitlines()]
    blocks: list[str] = []
    has_title = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if not blocks and stripped == stem:
            blocks.append(f"# {stripped}")
            has_title = True
            continue
        if CHAPTER_LINE.match(stripped):
            blocks.append(f"## {stripped}")
        else:
            blocks.append(stripped)
    if not has_title and blocks and not blocks[0].startswith("# "):
        blocks.insert(0, f"# {stem}")
    return ("\n\n".join(blocks).strip() + "\n") if blocks else ""


def _convert_txt(source: Path, stem: str) -> tuple[str, list[str], str]:
    text, enc = detect_and_decode_text(source.read_bytes())
    md = _normalize_txt_markdown(text, stem)
    return md, [], f"txt-native ({enc})"


def _apply_outside_code(text: str, replacer) -> str:
    """Apply line-level Markdown transforms outside fenced code blocks and inline code spans."""
    out: list[str] = []
    fence_marker: str | None = None
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        fence = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence:
            marker = fence.group(1)
            token = stripped.strip()
            if fence_marker is None:
                fence_marker = marker
            elif token and set(token) == {fence_marker[0]} and len(token) >= len(fence_marker):
                fence_marker = None
            out.append(line)
            continue
        if fence_marker is not None:
            out.append(line)
            continue
        segments = re.split(r"(`+[^`\n]*`+)", line)
        out.append("".join(seg if idx % 2 == 1 else replacer(seg) for idx, seg in enumerate(segments)))
    return "".join(out)


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    pos = index - 1
    while pos >= 0 and text[pos] == "\\":
        backslashes += 1
        pos -= 1
    return backslashes % 2 == 1


def _convert_md(source: Path, reader_dir: Path) -> tuple[str, list[str], str]:
    text, enc = detect_and_decode_text(source.read_bytes())
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    assets_dir = reader_dir / "assets"
    by_hash: dict[str, str] = {}
    used: set[str] = set()
    review: list[str] = []
    ordinal = 0

    def rewrite_md_img(match: re.Match) -> str:
        nonlocal ordinal
        full = match.group(0)
        if _is_escaped(match.string, match.start()):
            return full
        target = unquote(match.group(1).strip().strip("<>"))
        alt = full[2:full.index("](")]
        if target.startswith("data:image/"):
            ordinal += 1
            rel = _extract_data_uri_image(target, assets_dir, by_hash, used, ordinal)
            if rel:
                return f"![{alt}]({rel})"
            review.append("Markdown 中存在无法解码的嵌入图片 URI")
            return f"[图片：{alt or target[:32]}]"
        elif not target.startswith(("http://", "https://", "#")):
            review.append(f"Markdown 包含本地相对图片引用（{target}），单文件导入未附带该图片文件")
            return f"[{alt or '缺失本地图片'}：{target}]"
        return full

    normalized = _apply_outside_code(text, lambda segment: MARKDOWN_IMAGE.sub(rewrite_md_img, segment))
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    return normalized, list(dict.fromkeys(review)), f"markdown-native ({enc})"


class _RenderedImageScanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.targets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "img" and (src := attr_map.get("src")):
            self.targets.append(src)
        if tag in {"img", "source"} and (srcset := attr_map.get("srcset")):
            while srcset := srcset.lstrip(" \t\n\r\f,"):
                fields = srcset.split(None, 1)
                candidate = fields[0].rstrip(",")
                if candidate:
                    self.targets.append(candidate)
                srcset = fields[1] if len(fields) > 1 else ""
                if not fields[0].endswith(","):
                    _, _, srcset = srcset.partition(",")


def _collect_markdown_assets(markdown_path: Path, reader_dir: Path) -> tuple[list[str], list[str], list[str]]:
    text = markdown_path.read_text(encoding="utf-8")
    referenced: list[str] = []
    seen = set()
    broken: list[str] = []
    external_or_unextracted: list[str] = []

    raw_targets: list[str] = []
    if pandoc := pandoc_path():
        rendered = subprocess.run(
            [pandoc, "--sandbox", "--from=gfm", "--to=html"],
            input=text.encode("utf-8"),
            capture_output=True,
            check=True,
            timeout=60,
        )
        scanner = _RenderedImageScanner()
        scanner.feed(rendered.stdout.decode("utf-8", errors="replace"))
        scanner.close()
        raw_targets = scanner.targets
    else:
        def scan_segment(segment: str) -> str:
            cleaned = re.sub(r"<!--.*?-->", "", segment, flags=re.DOTALL)
            for match in MARKDOWN_IMAGE.finditer(cleaned):
                if not _is_escaped(cleaned, match.start()):
                    raw_targets.append(match.group(1))
            for match in HTML_IMG_SRC.finditer(cleaned):
                raw_targets.append(match.group(1) or match.group(2) or match.group(3) or "")
            return segment

        _apply_outside_code(text, scan_segment)

    reader_resolved = reader_dir.resolve()
    for raw in raw_targets:
        decoded = unquote(raw.strip().strip("<>"))
        if not decoded or decoded.startswith(("http://", "https://", "data:")):
            external_or_unextracted.append(decoded)
            continue
        pure = PurePosixPath(decoded)
        if pure.is_absolute() or ".." in pure.parts or "\\" in decoded or pure.suffix.lower() not in IMAGE_TYPES:
            broken.append(decoded)
            continue
        resolved = (reader_dir / decoded).resolve()
        if not resolved.is_relative_to(reader_resolved) or resolved.is_symlink() or not resolved.is_file() or resolved.stat().st_size == 0:
            broken.append(decoded)
            continue
        rel = pure.as_posix()
        if rel not in seen:
            seen.add(rel)
            referenced.append(rel)
    return referenced, broken, external_or_unextracted


def validate_ebook_package(
    source: Path,
    package: Path,
    *,
    format_id: str,
    adapter: str,
    source_sha256: str,
    unit_count: int,
    unit_label: str,
    extra_failures: list[str] | None = None,
    extra_review: list[str] | None = None,
    extra_details: dict | None = None,
) -> dict:
    failures: list[str] = list(extra_failures or [])
    review: list[str] = list(extra_review or [])
    reader_dir = package / "reader"
    index = reader_dir / "index.md"

    source_match = False
    try:
        source_match = sha256_file(source) == source_sha256
    except OSError:
        source_match = False
    if not source_match:
        failures.append("source file changed or is unreadable during validation")

    md_non_empty = False
    index_sha = None
    referenced: list[str] = []
    broken: list[str] = []
    orphan_assets: list[str] = []
    asset_hashes: dict[str, str] = {}

    if index.is_file() and not index.is_symlink():
        try:
            content = index.read_text(encoding="utf-8")
            md_non_empty = bool(content.strip())
            index_sha = sha256_file(index)
            referenced, broken, _ = _collect_markdown_assets(index, reader_dir)
        except (OSError, UnicodeDecodeError):
            failures.append("reader/index.md is not readable UTF-8")
    else:
        failures.append("missing reader/index.md")

    if not md_non_empty and "missing reader/index.md" not in failures:
        failures.append("converted Markdown content is empty")
    if broken:
        failures.append(f"missing or unsafe referenced image assets: {', '.join(broken[:5])}")

    assets_root = reader_dir / "assets"
    actual_files: set[str] = set()
    if assets_root.is_dir():
        for item in sorted(assets_root.rglob("*")):
            if item.is_symlink() or not item.is_file():
                continue
            actual_files.add(item.relative_to(reader_dir).as_posix())
    orphan_assets = sorted(actual_files - set(referenced))
    if orphan_assets:
        failures.append(f"unreferenced asset files in reader/assets: {', '.join(orphan_assets[:5])}")

    for rel in referenced:
        asset_hashes[rel] = sha256_file(reader_dir / rel)

    status = "failed" if failures else "needs-review" if review else "passed"
    checks = {
        "source_fingerprint_match": source_match,
        "markdown_non_empty": md_non_empty,
        "referenced_assets_complete": not broken,
        "no_orphan_assets": not orphan_assets,
    }
    report = {
        "validator": "ebook-package-validator",
        "status": status,
        "format": format_id,
        "adapter": adapter,
        "source": str(source),
        "source_sha256": source_sha256,
        "unit_count": unit_count,
        "unit_label": unit_label,
        "reader_markdown": str(index),
        "index_sha256": index_sha,
        "asset_count": len(referenced),
        "checks": checks,
        "failures": list(dict.fromkeys(failures)),
        "review": list(dict.fromkeys(review)),
        "validated_at": _now_iso(),
    }
    if extra_details:
        report["format_details"] = extra_details
    return report, referenced, asset_hashes


def convert_ebook_to_package(
    source: Path,
    package: Path,
    *,
    format_id: str,
    source_sha256: str,
    original_name: str,
    unit_count: int,
    unit_label: str,
    progress_callback: Callable[[str, float, str], None] | None = None,
) -> dict:
    if package.exists() or os.path.lexists(package):
        raise FileExistsError(f"target package already exists: {package}")
    package.parent.mkdir(parents=True, exist_ok=True)
    stem = Path(original_name).stem or "ebook"

    with tempfile.TemporaryDirectory(prefix=".ebook-stage-", dir=package.parent) as tmp:
        stage_root = Path(tmp)
        staged_pkg = stage_root / "package"
        reader_dir = staged_pkg / "reader"
        reports_dir = staged_pkg / "reports"
        evidence_dir = staged_pkg / "evidence"
        work_dir = stage_root / "work"
        for d in (reader_dir, reports_dir, evidence_dir, work_dir):
            d.mkdir(parents=True, exist_ok=True)

        extra_failures: list[str] = []
        extra_review: list[str] = []
        extra_details: dict | None = None
        adapter = format_id

        if progress_callback is not None:
            progress_callback("parsing", 0.15, "提取与转换电子书内容")

        if format_id == "epub":
            markdown, extra_review, adapter = _convert_epub(source, reader_dir, work_dir, stem)
        elif format_id in {"mobi", "azw3"}:
            markdown, extra_review, adapter = _convert_mobi(source, reader_dir, work_dir, stem)
        elif format_id == "fb2":
            markdown, extra_review, adapter = _convert_fb2(source, reader_dir, work_dir, stem)
        elif format_id == "docx":
            markdown, docx_report, adapter = _convert_docx_package(source, reader_dir, work_dir, source_sha256)
            extra_failures = list(docx_report.get("failures", []))
            extra_review = list(docx_report.get("review", []))
            extra_details = {k: docx_report[k] for k in (
                "validator", "source_body_text_characters", "markdown_text_characters",
                "body_text_matches", "source_tables", "markdown_tables",
                "source_image_occurrences", "markdown_image_occurrences",
            ) if k in docx_report}
        elif format_id == "doc":
            markdown, extra_review, adapter = _convert_doc(source, reader_dir, work_dir, stem)
        elif format_id == "odt":
            markdown, extra_review = _convert_via_pandoc_ast(source, "odt", reader_dir, work_dir, title=stem)
            adapter = "pandoc-odt"
        elif format_id == "rtf":
            markdown, extra_review, adapter = _convert_rtf(source, reader_dir, work_dir, stem)
        elif format_id == "html":
            markdown, extra_review, adapter = _convert_html(source, reader_dir, work_dir, stem)
        elif format_id == "txt":
            markdown, extra_review, adapter = _convert_txt(source, stem)
        elif format_id == "md":
            markdown, extra_review, adapter = _convert_md(source, reader_dir)
        elif format_id in {"pptx", "ppt"}:
            markdown, extra_review, adapter = _convert_pptx_or_ppt(source, format_id, reader_dir, work_dir, stem)
        else:
            raise ValueError(f"unsupported format: {format_id}")

        (reader_dir / "index.md").write_text(markdown, encoding="utf-8")

        for icon_report_candidate in (
            work_dir / "inline-icon-normalization.json",
            work_dir / "epub_work" / "inline-icon-normalization.json",
            work_dir / "native_epub" / "evidence" / "inline-icon-normalization.json",
        ):
            if icon_report_candidate.is_file():
                icon_report = json.loads(icon_report_candidate.read_text(encoding="utf-8"))
                (evidence_dir / "inline-icon-normalization.json").write_text(
                    json.dumps(icon_report, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                if icon_report.get("normalized_asset_count") or icon_report.get("review_candidate_count"):
                    extra_details = dict(extra_details or {})
                    extra_details["inline_icon_normalization"] = {
                        "normalized_asset_count": icon_report.get("normalized_asset_count", 0),
                        "converted_occurrence_count": icon_report.get("converted_occurrence_count", 0),
                        "removed_asset_count": icon_report.get("removed_asset_count", 0),
                        "review_candidate_count": icon_report.get("review_candidate_count", 0),
                        "normalized_assets": [
                            item["asset"] for item in icon_report.get("normalized_assets", [])
                        ],
                        "review_candidates": [
                            {"asset": item["asset"], "reason_code": item["reason_code"]}
                            for item in icon_report.get("review_candidates", [])
                        ],
                    }
                break

        if progress_callback is not None:
            progress_callback("validating", 0.78, "独立验收电子书结构")

        # Run independent validation against final package paths before atomic publish.
        report, referenced, asset_hashes = validate_ebook_package(
            source,
            staged_pkg,
            format_id=format_id,
            adapter=adapter,
            source_sha256=source_sha256,
            unit_count=unit_count,
            unit_label=unit_label,
            extra_failures=extra_failures,
            extra_review=extra_review,
            extra_details=extra_details,
        )
        final_index = package / "reader" / "index.md"
        report["reader_markdown"] = str(final_index)
        (reports_dir / "validation-result.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        publication = {
            "status": "published",
            "format": format_id,
            "adapter": adapter,
            "source": str(source),
            "source_sha256": source_sha256,
            "markdown": str(final_index),
            "index_sha256": report["index_sha256"],
            "images": referenced,
            "image_count": len(referenced),
            "asset_hashes": asset_hashes,
            "published_at": _now_iso(),
        }
        (evidence_dir / "publication.json").write_text(
            json.dumps(publication, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        staged_pkg.replace(package)
        return report
