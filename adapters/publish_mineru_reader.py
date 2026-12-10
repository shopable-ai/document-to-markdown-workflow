#!/usr/bin/env python3
"""Publish a MinerU ZIP as Markdown with only its referenced reading assets."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile


IMAGE_EXTENSIONS = {".apng", ".avif", ".bmp", ".gif", ".ico", ".jpeg", ".jpg", ".png", ".svg", ".tif", ".tiff", ".webp"}
RAW_MARKDOWN = "markdown.md"


def relative_asset_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or ".." in path.parts or any(char in value for char in "\\:\x00"):
        raise ValueError(f"image path must stay inside the reader package: {value!r}")
    return path


def middle_json_image_paths(document: object) -> set[str]:
    """Collect image asset paths explicitly recorded in MinerU Middle JSON."""
    paths: set[str] = set()
    stack: list[object] = [document]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            image_path = current.get("image_path")
            if isinstance(image_path, str) and image_path:
                paths.add(image_path)
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return paths


def archive_middle_images(archive: ZipFile, members: set[str]) -> set[str] | None:
    if "middle_json.json" not in members:
        return None
    try:
        document = json.loads(archive.read("middle_json.json").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid middle_json.json: {exc}") from exc
    if isinstance(document, dict) and isinstance(document.get("pages"), list):
        return middle_json_image_paths(document)
    return None


class ImageReferences(HTMLParser):
    def __init__(
        self,
        *,
        archive_members: set[str] | None = None,
        middle_images: set[str] | None = None,
        prose_targets: set[str | None] | None = None,
    ) -> None:
        super().__init__()
        self.paths: set[PurePosixPath] = set()
        self.ignored_targets: set[str | None] = set()
        self.archive_members = archive_members
        self.middle_images = middle_images
        self.prose_targets = prose_targets

    def _is_non_asset_prose(self, target: str | None) -> bool:
        """True when an image reference comes from unescaped prose rather than an archived asset."""
        if self.prose_targets is not None and target in self.prose_targets:
            return True
        if not target:
            return self.middle_images is not None
        url = urlsplit(target)
        unquoted = unquote(url.path)
        path = PurePosixPath(unquoted)
        if self.archive_members is not None and path.as_posix() in self.archive_members:
            return False
        if self.middle_images is not None and (path.as_posix() in self.middle_images or unquoted in self.middle_images):
            return False
        if unquoted.lstrip("./").startswith("images/"):
            return False
        if self.middle_images is not None:
            return True
        if url.scheme or url.netloc:
            return False
        if not path.parts or path.is_absolute() or ".." in path.parts or any(char in unquoted for char in "\\:\x00"):
            return False
        return path.suffix.lower() not in IMAGE_EXTENSIONS

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "img":
            target = attributes.get("src")
            if self._is_non_asset_prose(target):
                self.ignored_targets.add(target)
                return
            if not target:
                raise ValueError("an embedded image has no src")
        elif tag == "a" and (target := attributes.get("href")):
            if PurePosixPath(unquote(urlsplit(target).path)).suffix.lower() not in IMAGE_EXTENSIONS:
                return
        else:
            return
        url = urlsplit(target)
        if url.scheme or url.netloc:
            if tag == "a":
                return  # Web links do not have to travel with the reader copy.
            raise ValueError(f"embedded image must be local: {target!r}")
        self.paths.add(relative_asset_path(unquote(url.path)))


def _parse_image_references(
    markdown: bytes,
    *,
    archive_members: set[str] | None = None,
    middle_images: set[str] | None = None,
    prose_targets: set[str | None] | None = None,
) -> ImageReferences:
    # Use the same GFM rendering semantics for inline, reference-style and HTML images.
    # Images in code fences or HTML comments do not enter the rendered asset list.
    result = subprocess.run(
        ["pandoc", "--from=gfm", "--to=html"], input=markdown, capture_output=True, check=True, timeout=60
    )
    parser = ImageReferences(
        archive_members=archive_members, middle_images=middle_images, prose_targets=prose_targets,
    )
    parser.feed(result.stdout.decode("utf-8"))
    parser.close()
    return parser


def image_references(
    markdown: bytes,
    *,
    archive_members: set[str] | None = None,
    middle_images: set[str] | None = None,
    prose_targets: set[str | None] | None = None,
) -> set[PurePosixPath]:
    return _parse_image_references(
        markdown, archive_members=archive_members, middle_images=middle_images, prose_targets=prose_targets,
    ).paths


def reviewed_images(pairs: list[list[str]], added: set[PurePosixPath]) -> dict[PurePosixPath, str]:
    reviewed = {}
    for value, reason in pairs:
        path = relative_asset_path(value)
        if path in reviewed or not reason.strip():
            raise ValueError(f"each supplemental image needs one specific review reason: {path}")
        reviewed[path] = reason.strip()
    if added - reviewed.keys():
        raise ValueError(f"new image references require individual review: {', '.join(map(str, sorted(added - reviewed.keys())))}")
    if reviewed.keys() - added:
        raise ValueError(f"review entries must refer to new image references: {', '.join(map(str, sorted(reviewed.keys() - added)))}")
    return reviewed


def publish(args: argparse.Namespace) -> dict:
    if Path(args.name).name != args.name or not args.name.endswith(".md") or "\\" in args.name:
        raise ValueError("--name must be a Markdown filename")
    output = args.reader_dir.absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"reader directory already exists: {output}")
    with ZipFile(args.archive) as archive:
        filenames = [info.filename for info in archive.infolist() if not info.is_dir()]
        members = set(filenames)
        if len(filenames) != len(members):
            raise ValueError("archive contains duplicate file names")
        if RAW_MARKDOWN not in members:
            raise ValueError(f"archive must contain {RAW_MARKDOWN} at its root")
        if damaged := archive.testzip():
            raise ValueError(f"damaged MinerU archive entry: {damaged}")
        raw_markdown = archive.read(RAW_MARKDOWN)
        middle_images = archive_middle_images(archive, members)
        original_parsed = _parse_image_references(
            raw_markdown, archive_members=members, middle_images=middle_images,
        )
        original_refs = original_parsed.paths
        markdown = args.markdown.read_bytes() if args.markdown else raw_markdown
        requested = (
            image_references(
                markdown, archive_members=members, prose_targets=original_parsed.ignored_targets,
            )
            if args.markdown else original_refs
        )
        reviews = reviewed_images(args.reviewed_image, requested - original_refs)
        archive_images = {
            name for name in members if PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS
        }
        sources = {}
        for asset in sorted(requested):
            if asset.parts[0] == args.name or asset.as_posix() == RAW_MARKDOWN:
                raise ValueError(f"image path conflicts with the Markdown file: {asset}")
            if asset.as_posix() in members:
                sources[asset] = None
            elif asset in reviews:
                draft_root = args.markdown.resolve().parent
                file = (draft_root / asset).resolve()
                if not file.is_relative_to(draft_root) or not file.is_file():
                    raise ValueError(f"reviewed supplemental image is missing or outside the draft directory: {asset}")
                sources[asset] = file
            else:
                raise ValueError(f"image referenced in Markdown is missing from the MinerU archive: {asset}")

        # Build a complete package before claiming a fresh output directory.
        with tempfile.TemporaryDirectory(prefix=".mineru-reader-", dir=output.parent) as stage:
            staged = Path(stage)
            for asset, file in sources.items():
                target = staged / asset
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.open(asset.as_posix()) if file is None else file.open("rb")
                with source, target.open("xb") as destination:
                    shutil.copyfileobj(source, destination)
            with (staged / args.name).open("xb") as destination:
                destination.write(markdown)
            output.mkdir()
            try:
                for item in staged.iterdir():
                    item.rename(output / item.name)
            except BaseException:
                shutil.rmtree(output)
                raise

    copied_from_archive = {asset.as_posix() for asset, file in sources.items() if file is None}
    return {
        "status": "published",
        "archive": str(args.archive.resolve()),
        "markdown": str(output / args.name),
        "image_count": len(sources),
        "images": [asset.as_posix() for asset in sources],
        "archive_only_image_count": len(archive_images - copied_from_archive),
        "reviewed_supplements": [
            {"path": asset.as_posix(), "reason": reason, "source": "archive" if sources[asset] is None else "draft"}
            for asset, reason in sorted(reviews.items())
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True, help="original MinerU ZIP containing markdown.md")
    parser.add_argument("--reader-dir", type=Path, required=True, help="new reader directory under an existing parent")
    parser.add_argument("--name", default=RAW_MARKDOWN, help="published Markdown filename")
    parser.add_argument("--markdown", type=Path, help="optional corrected Markdown draft")
    parser.add_argument(
        "--reviewed-image", nargs=2, action="append", default=[], metavar=("PATH", "REASON"),
        help="allow one newly referenced image and record its page-specific reason (repeat per image)",
    )
    args = parser.parse_args()
    try:
        report = publish(args)
    except (BadZipFile, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"MinerU reader publication failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
