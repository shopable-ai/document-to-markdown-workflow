"""Copy verified preview readers into portable local batches."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from workbench.single_book_server import APIError


DEFAULT_DIRECTORY = Path.home() / "Downloads" / "电子书导出"
PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "ebook-md-电子书格式内容修复-完整版.md"


@dataclass(frozen=True)
class Reader:
    id: str
    name: str
    markdown: Path
    digest: str
    assets: dict[str, Path]


def export_directory(value) -> Path:
    if value is None or value == str(DEFAULT_DIRECTORY):
        DEFAULT_DIRECTORY.mkdir(parents=True, exist_ok=True)
        return DEFAULT_DIRECTORY.resolve(strict=True)
    if not isinstance(value, str) or not value or len(value.splitlines()) != 1 or "\x00" in value:
        raise APIError(400, "invalid_directory", "请选择有效的本机导出文件夹。")
    path = Path(value).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise APIError(400, "invalid_directory", "请选择已存在的本机文件夹，或使用默认位置。")
    return path.resolve(strict=True)


def reader_names(readers: list[Reader]) -> dict[str, str]:
    taken = set()
    names = {}
    for reader in readers:
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", Path(reader.name).stem).strip(" .")
        stem = unicodedata.normalize("NFC", stem).encode("utf-8")[:160].decode("utf-8", "ignore").rstrip(" .") or "电子书"
        name = stem
        suffix = reader.id[:8]
        index = 1
        while name.casefold() in taken or (name + ".md").casefold() in taken:
            name = f"{stem}-{suffix}" if index == 1 else f"{stem}-{suffix}-{index}"
            index += 1
        taken.update((name.casefold(), (name + ".md").casefold()))
        names[reader.id] = name
    return names


def copy_reader_file(source: Path, destination: Path) -> str:
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as original:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise OSError("Reader source is no longer a regular file")
        destination.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with destination.open("xb") as copy:
            while block := original.read(1024**2):
                copy.write(block)
                digest.update(block)
        after = source.stat(follow_symlinks=False)
        fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
        if any(getattr(before, field) != getattr(after, field) for field in fields):
            raise OSError("Reader source changed during export")
        return digest.hexdigest()


def write_readers(root: Path, readers: list[Reader], group_size: int | None) -> tuple[list[dict], list[dict]]:
    groups = []
    entries = []
    names = reader_names(readers)
    if group_size is not None:
        prompt = PROMPT.read_text(encoding="utf-8").rstrip()
        (root / "提示词").mkdir()
    for number, reader in enumerate(readers):
        name = names[reader.id]
        group = f"第{number // group_size + 1:02d}组" if group_size is not None else None
        if group is not None:
            relative = Path("排版附件", group, name + ".md")
        else:
            relative = Path(name, "index.md") if reader.assets else Path(name + ".md")
        try:
            digest = copy_reader_file(reader.markdown, root / relative)
            if digest != reader.digest:
                raise OSError("Reader Markdown does not match the verified version")
            assets = {} if group is not None else {
                path: copy_reader_file(source, root / relative.parent / path)
                for path, source in reader.assets.items()
            }
        except OSError as exc:
            if isinstance(exc, (PermissionError, FileNotFoundError)):
                detail = "读取或写入失败，请检查书稿和目标目录。"
            else:
                detail = "复制失败或书稿已变化，请刷新后重试。"
            raise APIError(409, "export_copy_failed", f"{reader.name}：{detail}") from exc
        entries.append({"id": reader.id, "name": name, "file": relative.as_posix(), "sha256": digest,
                        "asset_hashes": assets, "asset_count": len(reader.assets), "group": group})
    if group_size is not None:
        for offset in range(0, len(entries), group_size):
            items = entries[offset:offset + group_size]
            group = items[0]["group"]
            listing = "\n".join(f'- {item["name"]}.md → {item["name"]}.md' +
                                ("（仅排版，保留图片引用）" if item["asset_count"] else "") for item in items)
            instructions = (
                "\n\n## 本批附件与成品\n\n"
                "按下列清单逐本处理。保留正文及图片引用的路径、顺序和出现次数。"
                "标为仅排版的附件只处理 Markdown。每本提供一个可下载的 Markdown，使用清单右侧的文件名。"
                "遇到缺稿、看不到的图片或无法完整交付的书，逐本说明待核范围。\n\n"
            )
            (root / "提示词" / (group + ".txt")).write_text(prompt + instructions + listing + "\n", encoding="utf-8")
            groups.append({"name": group, "count": len(items)})
        (root / "清单.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    return entries, groups


def publish_export(directory: Path, readers: list[Reader], mode: str, group_size: int) -> dict:
    export_id = uuid.uuid4().hex
    destination = directory / (datetime.now().strftime("%Y-%m-%d_%H%M%S") + "-" + export_id[:8])
    with tempfile.TemporaryDirectory(prefix=".ebook-export-", dir=directory) as staging:
        stage = Path(staging)
        books = stage / "books"
        books.mkdir(mode=0o700)
        entries, groups = write_readers(books, readers, group_size if mode == "attachments" else None)
        archive = None
        if mode == "zip":
            ready = stage / "archive"
            ready.mkdir(mode=0o700)
            archive = "电子书.zip"
            with ZipFile(ready / archive, "x", compression=ZIP_DEFLATED) as zip_file:
                for entry in entries:
                    relative = Path(entry["file"])
                    zip_file.write(books / relative, relative.as_posix())
                    for asset in entry["asset_hashes"]:
                        item = relative.parent / asset
                        zip_file.write(books / item, item.as_posix())
        else:
            ready = books
        if os.path.lexists(destination):
            raise APIError(409, "export_exists", "导出批次目录已存在，请重试。")
        ready.rename(destination)
    return {"id": export_id, "path": str(destination), "mode": mode, "count": len(readers),
            "archive": archive, "groups": groups}
