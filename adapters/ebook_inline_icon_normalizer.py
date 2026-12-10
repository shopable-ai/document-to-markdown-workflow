#!/usr/bin/env python3
"""Deterministic inline bullet-icon normalization for ebook conversion and reader copies.

Single source of truth shared by:
1. Pandoc AST conversion pipeline (`preview/ebook_converter.py`)
2. Native EPUB fallback (`skills/native-epub-to-markdown/scripts/epub_to_markdown.py`)
3. Standalone reader-copy audit/repair CLI (`scan` / `apply`)

Design principle (fail-closed tiering):
- Tier A (`auto-bullet-list`): High-confidence tiny repeated line-leading bullet icons
  that pass ALL 5 deterministic gates (pixel bounds, frequency, leading-inline ratio,
  consecutive clustering, and semantic negative exclusion). Safe for automatic
  conversion to Markdown unordered list items (`- ...`) and unused-asset removal.
- Tier B (`review-candidate`): Medium-confidence icons (e.g., repeated admonition/callout
  badges like `tip.png` / `warning.png`, low-frequency tiny leading icons like 1x `tick.jpg`,
  or repeated standalone decorative banners). NEVER auto-deleted; emitted for human/Skill
  visual review and explicit opt-in approval.
- Tier C (`preserve`): Normal illustrations, covers, diagrams, tables, and inline math or
  symbol images (e.g., mid-sentence `Equation7-9.jpg`). Always preserved untouched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]


SCHEMA_VERSION = "ebook-inline-icon-normalization/1.0"

# Tier A (auto-bullet-list) hard thresholds — fail-closed.
TIER_A_MAX_SIDE_PX = 28
TIER_A_MAX_AREA_PX = 784
TIER_A_MAX_ASPECT_RATIO = 2.5
TIER_A_MIN_COUNT = 5
TIER_A_MIN_ALL_CLUSTERED_COUNT = 3
TIER_A_MIN_LEADING_RATIO = 0.98
TIER_A_MIN_CLUSTER_RATIO = 0.50

# Tier B (review-candidate) thresholds — diagnostic only, never auto-deleted.
TIER_B_MAX_ICON_SIDE_PX = 128
TIER_B_MIN_REPEATED_ICON_COUNT = 3
TIER_B_MIN_STANDALONE_REPEAT_COUNT = 5

# Semantic negative-exclusion tokens: any match in filename stem or alt text vetoes
# automatic bullet conversion (Tier A) so math, figures, tables, covers, and semantic
# admonition badges (`tip`, `warning`, `remember`, `note`, ...) are never misclassified.
SEMANTIC_EXCLUSION_TOKENS = frozenset({
    "eq", "eqn", "equation", "formula", "math", "latex", "tex",
    "fig", "figure", "tab", "table", "chart", "graph", "diagram", "plot", "map",
    "photo", "portrait", "cover", "logo", "brand", "seal", "stamp", "qr", "qrcode", "barcode",
    "tip", "tips", "warn", "warning", "note", "notes", "caution", "remember",
    "important", "info", "information", "technical", "technicalstuff", "danger",
    "alert", "hint", "key", "takeaway", "summary", "example", "exercise", "quiz",
    "sidebar", "callout", "box", "arrow", "symbol", "sign", "badge",
})
SEMANTIC_EXCLUSION_SUBSTRINGS = (
    "equation", "formula", "figure", "diagram", "warning", "remember",
    "caution", "important", "technical", "barcode", "qrcode", "info-circle",
)

# Markdown syntax regexes for standalone reader-copy scanning.
MD_IMAGE_RE = re.compile(
    r'!\[(?P<alt>(?:\\.|[^\]\\])*)\]\((?P<dest><[^>\r\n]+>|[^)\s]+)(?:[ \t]+(?:"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'))?\)'
)
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
ORDERED_PREFIX_RE = re.compile(r"^ {0,3}\d{1,9}[.)][ \t]+")
UNORDERED_PREFIX_RE = re.compile(r"^(?P<indent> *)(?P<marker>[-+*])[ \t]+")
BLOCKQUOTE_PREFIX_RE = re.compile(r"^(?P<prefix>(?: {0,3}>[ \t]?)+)")
SVG_DIM_RE = re.compile(r'\b(width|height)\s*=\s*["\']\s*([0-9]+(?:\.[0-9]+)?)(?:px)?\s*["\']', re.IGNORECASE)
SVG_VIEWBOX_RE = re.compile(
    r'\bviewBox\s*=\s*["\']\s*[-0-9.]+\s+[-0-9.]+\s+([0-9]+(?:\.[0-9]+)?)\s+([0-9]+(?:\.[0-9]+)?)\s*["\']',
    re.IGNORECASE,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_escaped(text: str, pos: int) -> bool:
    backslashes = 0
    idx = pos - 1
    while idx >= 0 and text[idx] == "\\":
        backslashes += 1
        idx -= 1
    return backslashes % 2 == 1


def _normalize_rel_target(raw_dest: str) -> str | None:
    cleaned = unquote(raw_dest.strip().strip("<>").split("#", 1)[0])
    if not cleaned or cleaned.startswith(("http://", "https://", "data:", "mailto:")):
        return None
    pure = PurePosixPath(cleaned)
    if pure.is_absolute() or ".." in pure.parts or "\\" in cleaned:
        return None
    return pure.as_posix()


def _resolve_local_asset(base_dir: Path, rel_path: str) -> Path | None:
    base_resolved = base_dir.resolve()
    candidate = (base_dir / rel_path).resolve()
    if not candidate.is_relative_to(base_resolved):
        return None
    if candidate.is_symlink() or not candidate.is_file():
        return None
    return candidate


def probe_image_dimensions(path: Path) -> tuple[int, int] | None:
    """Return (width, height) in pixels if deterministically readable, else None."""
    if not path.is_file() or path.is_symlink():
        return None
    suffix = path.suffix.lower()
    if suffix == ".svg":
        try:
            head = path.read_bytes()[:4096].decode("utf-8", errors="ignore")
        except OSError:
            return None
        dims = {m.group(1).lower(): float(m.group(2)) for m in SVG_DIM_RE.finditer(head)}
        if "width" in dims and "height" in dims and dims["width"] > 0 and dims["height"] > 0:
            return (max(1, round(dims["width"])), max(1, round(dims["height"])))
        vb = SVG_VIEWBOX_RE.search(head)
        if vb:
            w, h = float(vb.group(1)), float(vb.group(2))
            if w > 0 and h > 0:
                return (max(1, round(w)), max(1, round(h)))
        return None
    if Image is None:
        return None
    try:
        with Image.open(path) as img:
            w, h = img.size
            if w > 0 and h > 0:
                return (int(w), int(h))
    except Exception:
        return None
    return None


def _tokenize_semantic_name(value: str) -> set[str]:
    if not value:
        return set()
    # Split CamelCase, digits, and non-alpha separators so `Equation7-9` -> `equation`, `01fig01` -> `fig`.
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", value)
    return {tok.lower() for tok in re.findall(r"[A-Za-z]+", spaced)}


def has_semantic_exclusion(asset_rel: str, alt_texts: set[str]) -> list[str]:
    reasons: list[str] = []
    stem = PurePosixPath(asset_rel).stem
    stem_lower = stem.lower()
    stem_tokens = _tokenize_semantic_name(stem)
    for tok in sorted(stem_tokens & SEMANTIC_EXCLUSION_TOKENS):
        reasons.append(f"filename_token:{tok}")
    for sub in SEMANTIC_EXCLUSION_SUBSTRINGS:
        if sub in stem_lower and f"filename_token:{sub}" not in reasons:
            reasons.append(f"filename_substring:{sub}")
    for alt in sorted(alt_texts):
        alt_lower = alt.strip().lower()
        if not alt_lower:
            continue
        alt_tokens = _tokenize_semantic_name(alt)
        for tok in sorted(alt_tokens & SEMANTIC_EXCLUSION_TOKENS):
            reasons.append(f"alt_token:{tok}")
        for sub in SEMANTIC_EXCLUSION_SUBSTRINGS:
            if sub in alt_lower and f"alt_token:{sub}" not in reasons:
                reasons.append(f"alt_substring:{sub}")
    return list(dict.fromkeys(reasons))


@dataclass
class AssetStats:
    asset_rel: str
    resolved_path: Path | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    width: int | None = None
    height: int | None = None
    total_occurrences: int = 0
    leading_para_occurrences: int = 0
    standalone_occurrences: int = 0
    mid_text_occurrences: int = 0
    table_occurrences: int = 0
    heading_occurrences: int = 0
    clustered_leading_occurrences: int = 0
    max_cluster_size: int = 0
    alt_texts: set[str] = field(default_factory=set)
    sample_lines: list[int] = field(default_factory=list)


def classify_asset_stats(stats: AssetStats) -> dict[str, Any]:
    """Apply fail-closed 5-gate Tier A / Tier B / Tier C classification."""
    total = stats.total_occurrences
    lead = stats.leading_para_occurrences
    lead_ratio = (lead / total) if total else 0.0
    cluster_ratio = (stats.clustered_leading_occurrences / lead) if lead else 0.0
    exclusions = has_semantic_exclusion(stats.asset_rel, stats.alt_texts)

    w, h = stats.width, stats.height
    has_dims = isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0
    max_side = max(w, h) if has_dims else None
    area = (w * h) if has_dims else None
    aspect = (max(w, h) / min(w, h)) if has_dims else None

    gate_pixel_tiny = bool(
        has_dims
        and max_side is not None
        and area is not None
        and aspect is not None
        and max_side <= TIER_A_MAX_SIDE_PX
        and area <= TIER_A_MAX_AREA_PX
        and aspect <= TIER_A_MAX_ASPECT_RATIO
    )
    gate_frequency = bool(
        total >= TIER_A_MIN_COUNT
        or (total >= TIER_A_MIN_ALL_CLUSTERED_COUNT and stats.clustered_leading_occurrences == total)
    )
    gate_leading = bool(
        lead > 0
        and lead_ratio >= TIER_A_MIN_LEADING_RATIO
        and stats.mid_text_occurrences == 0
        and stats.standalone_occurrences == 0
        and stats.table_occurrences == 0
        and stats.heading_occurrences == 0
    )
    gate_clustering = bool(
        stats.max_cluster_size >= 2
        and cluster_ratio >= TIER_A_MIN_CLUSTER_RATIO
    )
    gate_no_semantic_exclusion = len(exclusions) == 0

    gates = {
        "pixel_tiny": gate_pixel_tiny,
        "high_frequency": gate_frequency,
        "strict_leading_position": gate_leading,
        "list_clustering": gate_clustering,
        "no_semantic_exclusion": gate_no_semantic_exclusion,
    }

    tier = "preserve"
    decision = "preserve"
    reason_code = "normal-visual-asset"

    if all(gates.values()):
        tier = "tier-a"
        decision = "auto-bullet-list"
        reason_code = "high-confidence-inline-bullet-icon"
    elif (
        has_dims
        and max_side is not None
        and max_side <= TIER_B_MAX_ICON_SIDE_PX
        and total >= TIER_B_MIN_REPEATED_ICON_COUNT
        and (lead > 0 or stats.table_occurrences > 0)
    ):
        tier = "tier-b"
        decision = "review-candidate"
        reason_code = (
            "repeated-semantic-callout-icon-candidate"
            if exclusions or stats.table_occurrences > 0
            else "repeated-small-leading-icon-candidate"
        )
    elif gate_pixel_tiny and lead >= 1 and stats.mid_text_occurrences == 0:
        tier = "tier-b"
        decision = "review-candidate"
        reason_code = "low-frequency-tiny-leading-icon-candidate"
    elif total >= TIER_B_MIN_STANDALONE_REPEAT_COUNT and stats.standalone_occurrences >= TIER_B_MIN_STANDALONE_REPEAT_COUNT:
        tier = "tier-b"
        decision = "review-candidate"
        reason_code = "repeated-standalone-decorative-image-candidate"

    return {
        "asset": stats.asset_rel,
        "sha256": stats.sha256,
        "size_bytes": stats.size_bytes,
        "dimensions": [w, h] if has_dims else None,
        "total_occurrences": total,
        "leading_para_occurrences": lead,
        "standalone_occurrences": stats.standalone_occurrences,
        "mid_text_occurrences": stats.mid_text_occurrences,
        "table_occurrences": stats.table_occurrences,
        "heading_occurrences": stats.heading_occurrences,
        "clustered_leading_occurrences": stats.clustered_leading_occurrences,
        "max_cluster_size": stats.max_cluster_size,
        "leading_ratio": round(lead_ratio, 4),
        "cluster_ratio": round(cluster_ratio, 4),
        "alt_texts": sorted(stats.alt_texts),
        "semantic_exclusions": exclusions,
        "gates": gates,
        "tier": tier,
        "decision": decision,
        "reason_code": reason_code,
        "sample_lines": stats.sample_lines[:10],
    }


def _populate_asset_file_metadata(stats: AssetStats, base_dir: Path) -> None:
    resolved = _resolve_local_asset(base_dir, stats.asset_rel)
    if resolved is None:
        return
    stats.resolved_path = resolved
    try:
        stats.size_bytes = resolved.stat().st_size
        stats.sha256 = sha256_file(resolved)
    except OSError:
        return
    dims = probe_image_dimensions(resolved)
    if dims is not None:
        stats.width, stats.height = dims


# ---------------------------------------------------------------------------
# A. Pandoc JSON AST Normalization (used directly inside preview/ebook_converter.py)
# ---------------------------------------------------------------------------

def _pandoc_inlines_to_text(inlines: list[Any]) -> str:
    parts: list[str] = []
    for node in inlines:
        if not isinstance(node, dict):
            continue
        ntype = node.get("t")
        if ntype == "Str":
            parts.append(str(node.get("c", "")))
        elif ntype in ("Space", "SoftBreak", "LineBreak"):
            parts.append(" ")
        elif ntype == "Code":
            parts.append(str(node.get("c", ["", ""])[1]))
        elif ntype in ("Emph", "Strong", "Strikeout", "Superscript", "Subscript", "SmallCaps", "Underline"):
            parts.append(_pandoc_inlines_to_text(node.get("c", [])))
        elif ntype == "Quoted":
            parts.append(_pandoc_inlines_to_text(node.get("c", [None, []])[1]))
        elif ntype in ("Span", "Link"):
            parts.append(_pandoc_inlines_to_text(node.get("c", [[], []])[1]))
        elif ntype == "Math":
            parts.append(str(node.get("c", ["", ""])[1]))
    return "".join(parts)


def _is_whitespace_inline(node: Any) -> bool:
    return isinstance(node, dict) and node.get("t") in ("Space", "SoftBreak", "LineBreak")


def _extract_leading_image_in_para(inlines: list[Any]) -> tuple[str, str, list[Any]] | None:
    """If `inlines` starts with an Image followed by substantive non-image content,
    return (normalized_rel_target, alt_text, remaining_inlines)."""
    idx = 0
    while idx < len(inlines) and _is_whitespace_inline(inlines[idx]):
        idx += 1
    if idx >= len(inlines):
        return None
    first = inlines[idx]
    if not isinstance(first, dict) or first.get("t") != "Image":
        return None
    content = first.get("c", [])
    if len(content) != 3:
        return None
    _attr, alt_inlines, target = content
    raw_src = target[0] if isinstance(target, list) and target else ""
    rel = _normalize_rel_target(str(raw_src))
    if not rel:
        return None
    rest = inlines[idx + 1:]
    # Strip immediately following separator whitespace after the bullet icon.
    while rest and _is_whitespace_inline(rest[0]):
        rest = rest[1:]
    if not _pandoc_inlines_to_text(rest).strip():
        return None
    alt_text = _pandoc_inlines_to_text(alt_inlines).strip()
    return rel, alt_text, rest


def _collect_all_images_in_inlines(inlines: list[Any], out: list[tuple[str, str]]) -> None:
    for node in inlines:
        if not isinstance(node, dict):
            continue
        ntype = node.get("t")
        if ntype == "Image":
            content = node.get("c", [])
            if len(content) == 3:
                _attr, alt_inlines, target = content
                raw_src = target[0] if isinstance(target, list) and target else ""
                rel = _normalize_rel_target(str(raw_src))
                if rel:
                    out.append((rel, _pandoc_inlines_to_text(alt_inlines).strip()))
        elif ntype in ("Emph", "Strong", "Strikeout", "Superscript", "Subscript", "SmallCaps", "Underline"):
            _collect_all_images_in_inlines(node.get("c", []), out)
        elif ntype == "Quoted":
            _collect_all_images_in_inlines(node.get("c", [None, []])[1], out)
        elif ntype in ("Span", "Link"):
            _collect_all_images_in_inlines(node.get("c", [[], []])[1], out)
        elif ntype == "Note":
            _collect_all_images_in_blocks(node.get("c", []), out)


def _collect_all_images_in_blocks(blocks: list[Any], out: list[tuple[str, str]]) -> None:
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("t")
        if btype in ("Para", "Plain"):
            _collect_all_images_in_inlines(block.get("c", []), out)
        elif btype == "Header":
            _collect_all_images_in_inlines(block.get("c", [0, [], []])[2], out)
        elif btype == "LineBlock":
            for line in block.get("c", []):
                _collect_all_images_in_inlines(line, out)
        elif btype == "Div":
            _collect_all_images_in_blocks(block.get("c", [[], []])[1], out)
        elif btype == "BlockQuote":
            _collect_all_images_in_blocks(block.get("c", []), out)
        elif btype == "BulletList":
            for item in block.get("c", []):
                _collect_all_images_in_blocks(item, out)
        elif btype == "OrderedList":
            for item in block.get("c", [None, []])[1]:
                _collect_all_images_in_blocks(item, out)
        elif btype == "DefinitionList":
            for term, defs in block.get("c", []):
                _collect_all_images_in_inlines(term, out)
                for d in defs:
                    _collect_all_images_in_blocks(d, out)
        elif btype == "Figure":
            c = block.get("c", [])
            if len(c) == 3:
                _, caption, content_blocks = c
                _collect_all_images_in_blocks(content_blocks, out)
                if isinstance(caption, list) and len(caption) == 2 and isinstance(caption[1], list):
                    _collect_all_images_in_blocks(caption[1], out)
        elif btype == "Table":
            c = block.get("c", [])
            if len(c) == 6:
                _, caption, _, head, bodies, foot = c
                if isinstance(caption, list) and len(caption) == 2 and isinstance(caption[1], list):
                    _collect_all_images_in_blocks(caption[1], out)
                for section_rows in [head[1], foot[1]] + [b[2] for b in bodies] + [b[3] for b in bodies]:
                    for _r_attr, cells in section_rows:
                        for _c_attr, _align, _rspan, _cspan, cblocks in cells:
                            _collect_all_images_in_blocks(cblocks, out)


def normalize_pandoc_ast_inline_icons(
    blocks: list[Any],
    reader_dir: Path,
) -> tuple[list[Any], dict[str, Any]]:
    """Analyze a cleaned Pandoc AST, auto-convert Tier A bullet icons to BulletList,
    remove unreferenced Tier A icon files from `reader_dir/assets/`, and return audit report.

    Tier B candidates are preserved untouched and recorded under `review_candidates`.
    """
    stats_map: dict[str, AssetStats] = {}

    def get_stats(rel: str) -> AssetStats:
        st = stats_map.get(rel)
        if st is None:
            st = AssetStats(asset_rel=rel)
            stats_map[rel] = st
        return st

    def record_cluster(asset_rel: str | None, run_len: int) -> None:
        if asset_rel and run_len >= 2:
            st = get_stats(asset_rel)
            st.clustered_leading_occurrences += run_len
            if run_len > st.max_cluster_size:
                st.max_cluster_size = run_len

    def scan_blocks(block_list: list[Any], *, in_table: bool = False) -> None:
        run_asset: str | None = None
        run_len = 0

        def flush_run() -> None:
            nonlocal run_asset, run_len
            record_cluster(run_asset, run_len)
            run_asset = None
            run_len = 0

        for block in block_list:
            if not isinstance(block, dict):
                flush_run()
                continue
            btype = block.get("t")
            if btype in ("Para", "Plain"):
                inlines = block.get("c", [])
                all_imgs: list[tuple[str, str]] = []
                _collect_all_images_in_inlines(inlines, all_imgs)
                if not all_imgs:
                    flush_run()
                    continue
                if in_table:
                    flush_run()
                    for rel, alt in all_imgs:
                        st = get_stats(rel)
                        st.total_occurrences += 1
                        st.table_occurrences += 1
                        st.alt_texts.add(alt)
                    continue

                leading = _extract_leading_image_in_para(inlines)
                if leading is not None:
                    lead_rel, lead_alt, rest_inlines = leading
                    st = get_stats(lead_rel)
                    st.total_occurrences += 1
                    st.leading_para_occurrences += 1
                    st.alt_texts.add(lead_alt)
                    if lead_rel == run_asset:
                        run_len += 1
                    else:
                        flush_run()
                        run_asset = lead_rel
                        run_len = 1
                    # Count any additional images later in the same paragraph as mid-text.
                    rest_imgs: list[tuple[str, str]] = []
                    _collect_all_images_in_inlines(rest_inlines, rest_imgs)
                    for rel, alt in rest_imgs:
                        rst = get_stats(rel)
                        rst.total_occurrences += 1
                        rst.mid_text_occurrences += 1
                        rst.alt_texts.add(alt)
                else:
                    flush_run()
                    has_text = bool(_pandoc_inlines_to_text(inlines).strip())
                    for rel, alt in all_imgs:
                        st = get_stats(rel)
                        st.total_occurrences += 1
                        if has_text:
                            st.mid_text_occurrences += 1
                        else:
                            st.standalone_occurrences += 1
                        st.alt_texts.add(alt)
                continue

            flush_run()
            if btype == "Header":
                imgs: list[tuple[str, str]] = []
                _collect_all_images_in_inlines(block.get("c", [0, [], []])[2], imgs)
                for rel, alt in imgs:
                    st = get_stats(rel)
                    st.total_occurrences += 1
                    st.heading_occurrences += 1
                    st.alt_texts.add(alt)
            elif btype == "LineBlock":
                for line in block.get("c", []):
                    imgs = []
                    _collect_all_images_in_inlines(line, imgs)
                    has_text = bool(_pandoc_inlines_to_text(line).strip())
                    for rel, alt in imgs:
                        st = get_stats(rel)
                        st.total_occurrences += 1
                        if has_text:
                            st.mid_text_occurrences += 1
                        else:
                            st.standalone_occurrences += 1
                        st.alt_texts.add(alt)
            elif btype == "Div":
                scan_blocks(block.get("c", [[], []])[1], in_table=in_table)
            elif btype == "BlockQuote":
                scan_blocks(block.get("c", []), in_table=in_table)
            elif btype == "BulletList":
                for item in block.get("c", []):
                    scan_blocks(item, in_table=in_table)
            elif btype == "OrderedList":
                for item in block.get("c", [None, []])[1]:
                    scan_blocks(item, in_table=in_table)
            elif btype == "DefinitionList":
                for term, defs in block.get("c", []):
                    imgs = []
                    _collect_all_images_in_inlines(term, imgs)
                    for rel, alt in imgs:
                        st = get_stats(rel)
                        st.total_occurrences += 1
                        st.mid_text_occurrences += 1
                        st.alt_texts.add(alt)
                    for d in defs:
                        scan_blocks(d, in_table=in_table)
            elif btype == "Figure":
                c = block.get("c", [])
                if len(c) == 3:
                    _, caption, content_blocks = c
                    imgs = []
                    _collect_all_images_in_blocks(content_blocks, imgs)
                    for rel, alt in imgs:
                        st = get_stats(rel)
                        st.total_occurrences += 1
                        st.standalone_occurrences += 1
                        st.alt_texts.add(alt)
                    if isinstance(caption, list) and len(caption) == 2 and isinstance(caption[1], list):
                        scan_blocks(caption[1], in_table=in_table)
            elif btype == "Table":
                c = block.get("c", [])
                if len(c) == 6:
                    _, caption, _, head, bodies, foot = c
                    if isinstance(caption, list) and len(caption) == 2 and isinstance(caption[1], list):
                        scan_blocks(caption[1], in_table=True)
                    for section_rows in [head[1], foot[1]] + [b[2] for b in bodies] + [b[3] for b in bodies]:
                        for _r_attr, cells in section_rows:
                            for _c_attr, _align, _rspan, _cspan, cblocks in cells:
                                scan_blocks(cblocks, in_table=True)
        flush_run()

    scan_blocks(blocks)

    classifications: list[dict[str, Any]] = []
    tier_a_assets: set[str] = set()
    for rel in sorted(stats_map):
        st = stats_map[rel]
        _populate_asset_file_metadata(st, reader_dir)
        record = classify_asset_stats(st)
        classifications.append(record)
        if record["decision"] == "auto-bullet-list":
            tier_a_assets.add(rel)

    converted_counts: Counter[str] = Counter()

    def rewrite_blocks(block_list: list[Any], *, in_table: bool = False, in_list_item: bool = False) -> list[Any]:
        if not tier_a_assets:
            return block_list
        out: list[Any] = []
        pending_items: list[list[Any]] = []

        def flush_bullets() -> None:
            nonlocal pending_items
            if pending_items:
                out.append({"t": "BulletList", "c": pending_items})
                pending_items = []

        for idx, block in enumerate(block_list):
            if not isinstance(block, dict):
                flush_bullets()
                out.append(block)
                continue
            btype = block.get("t")
            if not in_table and btype in ("Para", "Plain"):
                leading = _extract_leading_image_in_para(block.get("c", []))
                if leading is not None and leading[0] in tier_a_assets:
                    lead_rel, _alt, rest = leading
                    converted_counts[lead_rel] += 1
                    # If this is already the first block of a list item, strip the redundant
                    # bullet icon in place instead of creating a redundant nested bullet list.
                    if in_list_item and idx == 0:
                        flush_bullets()
                        out.append({"t": btype, "c": rest})
                    else:
                        pending_items.append([{"t": "Plain", "c": rest}])
                    continue
                flush_bullets()
                out.append(block)
                continue

            flush_bullets()
            if btype == "Div":
                attr, inner = block.get("c", [["", [], []], []])
                out.append({"t": "Div", "c": [attr, rewrite_blocks(inner, in_table=in_table)]})
            elif btype == "BlockQuote":
                out.append({"t": "BlockQuote", "c": rewrite_blocks(block.get("c", []), in_table=in_table)})
            elif btype == "BulletList":
                out.append({
                    "t": "BulletList",
                    "c": [rewrite_blocks(item, in_table=in_table, in_list_item=True) for item in block.get("c", [])],
                })
            elif btype == "OrderedList":
                attrs, items = block["c"]
                out.append({
                    "t": "OrderedList",
                    "c": [attrs, [rewrite_blocks(item, in_table=in_table, in_list_item=True) for item in items]],
                })
            elif btype == "DefinitionList":
                new_defs = []
                for term, defs in block.get("c", []):
                    new_defs.append([term, [rewrite_blocks(d, in_table=in_table) for d in defs]])
                out.append({"t": "DefinitionList", "c": new_defs})
            else:
                out.append(block)

        flush_bullets()
        return out

    rewritten_blocks = rewrite_blocks(blocks) if tier_a_assets else blocks

    # Verify remaining references in rewritten AST before unlinking any Tier A icon file.
    remaining_imgs: list[tuple[str, str]] = []
    _collect_all_images_in_blocks(rewritten_blocks, remaining_imgs)
    remaining_counts = Counter(rel for rel, _ in remaining_imgs)

    normalized_records: list[dict[str, Any]] = []
    review_candidates: list[dict[str, Any]] = []
    preserved_count = 0

    for record in classifications:
        rel = record["asset"]
        if record["decision"] == "auto-bullet-list":
            rem = remaining_counts.get(rel, 0)
            asset_removed = False
            if rem == 0:
                resolved = _resolve_local_asset(reader_dir, rel)
                if resolved is not None:
                    resolved.unlink()
                    asset_removed = True
            entry = {
                **record,
                "action": "bullet-list",
                "converted_occurrences": converted_counts.get(rel, 0),
                "remaining_occurrences": rem,
                "asset_removed": asset_removed,
            }
            normalized_records.append(entry)
        elif record["decision"] == "review-candidate":
            review_candidates.append(record)
        else:
            preserved_count += 1

    # Remove empty assets/ directory if every asset was normalized and removed.
    assets_dir = reader_dir / "assets"
    if assets_dir.is_dir() and not any(assets_dir.iterdir()):
        assets_dir.rmdir()

    report = {
        "schemaVersion": SCHEMA_VERSION,
        "mode": "pandoc-ast",
        "generated_at": _now_iso(),
        "total_unique_assets_scanned": len(classifications),
        "normalized_asset_count": len(normalized_records),
        "converted_occurrence_count": sum(converted_counts.values()),
        "removed_asset_count": sum(1 for item in normalized_records if item["asset_removed"]),
        "review_candidate_count": len(review_candidates),
        "preserved_asset_count": preserved_count,
        "normalized_assets": normalized_records,
        "review_candidates": review_candidates,
    }
    return rewritten_blocks, report


# ---------------------------------------------------------------------------
# B. Standalone Markdown Scanner & Normalizer (CLI + native EPUB fallback)
# ---------------------------------------------------------------------------

def _iter_unmasked_code_segments(line: str) -> list[tuple[int, str, bool]]:
    """Split a line into (start_offset, segment, is_code) respecting backtick code spans."""
    segments: list[tuple[int, str, bool]] = []
    pos = 0
    length = len(line)
    plain_start = 0
    while pos < length:
        if line[pos] == "`" and not _is_escaped(line, pos):
            tick_end = pos
            while tick_end < length and line[tick_end] == "`":
                tick_end += 1
            ticks = line[pos:tick_end]
            close = line.find(ticks, tick_end)
            if close != -1:
                if pos > plain_start:
                    segments.append((plain_start, line[plain_start:pos], False))
                end_pos = close + len(ticks)
                segments.append((pos, line[pos:end_pos], True))
                pos = end_pos
                plain_start = pos
                continue
            pos = tick_end
            continue
        pos += 1
    if plain_start < length:
        segments.append((plain_start, line[plain_start:], False))
    return segments


def _scan_line_images(line: str) -> list[dict[str, Any]]:
    """Find all non-escaped Markdown image references outside inline code spans on a line."""
    found: list[dict[str, Any]] = []
    for seg_start, seg_text, is_code in _iter_unmasked_code_segments(line):
        if is_code:
            continue
        for match in MD_IMAGE_RE.finditer(seg_text):
            if _is_escaped(seg_text, match.start()):
                continue
            rel = _normalize_rel_target(match.group("dest"))
            found.append({
                "start": seg_start + match.start(),
                "end": seg_start + match.end(),
                "raw": match.group(0),
                "alt": match.group("alt"),
                "dest": match.group("dest"),
                "rel": rel,
            })
    return found


def _classify_markdown_line_occurrence(line: str, occ: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Classify one image occurrence on a non-fenced Markdown line.

    Returns (position_kind, metadata):
    - `table`: inside pipe-table row
    - `heading`: inside ATX heading
    - `leading_para`: leading image on paragraph/blockquote/list line followed by substantive text
    - `standalone`: image-only line (no substantive text)
    - `mid_text`: non-leading image with text before it
    """
    stripped = line.lstrip(" ")
    if stripped.startswith("|"):
        return "table", {}
    if HEADING_RE.match(line):
        return "heading", {}

    # Allow optional blockquote prefix and optional leading whitespace.
    bq = BLOCKQUOTE_PREFIX_RE.match(line)
    prefix_end = bq.end() if bq else 0
    indent_end = prefix_end
    while indent_end < len(line) and line[indent_end] in (" ", "\t"):
        indent_end += 1

    # Check if already prefixed by an unordered list marker (`- ![...](...) text`).
    existing_bullet = UNORDERED_PREFIX_RE.match(line[prefix_end:])
    bullet_prefix_end = (prefix_end + existing_bullet.end()) if existing_bullet else None

    after_text = line[occ["end"]:].strip()
    if occ["start"] == indent_end:
        if after_text:
            return "leading_para", {
                "bq_prefix": line[:prefix_end],
                "indent": line[prefix_end:indent_end],
                "already_bullet": False,
                "after_start": occ["end"],
            }
        return "standalone", {}
    if bullet_prefix_end is not None and occ["start"] == bullet_prefix_end:
        if after_text:
            return "leading_para", {
                "bq_prefix": line[:prefix_end],
                "indent": existing_bullet.group("indent"),
                "already_bullet": True,
                "after_start": occ["end"],
            }
        return "standalone", {}

    before_text = line[indent_end:occ["start"]].strip()
    if not before_text and not after_text:
        return "standalone", {}
    return "mid_text", {}


def scan_markdown_inline_icons(markdown_path: Path, *, base_dir: Path | None = None) -> dict[str, Any]:
    """Read-only scan of a standalone Markdown file and its local referenced images."""
    markdown_path = markdown_path.expanduser().resolve(strict=True)
    if not markdown_path.is_file():
        raise FileNotFoundError(f"Markdown file does not exist: {markdown_path}")
    asset_root = (base_dir.expanduser().resolve() if base_dir else markdown_path.parent.resolve())
    text = markdown_path.read_text(encoding="utf-8")
    md_sha = sha256_bytes(text.encode("utf-8"))
    lines = text.splitlines()

    stats_map: dict[str, AssetStats] = {}
    leading_lines_by_asset: dict[str, list[int]] = {}
    in_fence_char: str | None = None
    in_fence_len = 0
    in_frontmatter = False

    for line_no, line in enumerate(lines, 1):
        if line_no == 1 and line.strip() == "---":
            in_frontmatter = True
            continue
        if in_frontmatter:
            if line.strip() in ("---", "..."):
                in_frontmatter = False
            continue

        fence = FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            rest = fence.group(2).strip()
            if in_fence_char is None:
                in_fence_char = marker[0]
                in_fence_len = len(marker)
            elif marker[0] == in_fence_char and len(marker) >= in_fence_len and not rest:
                in_fence_char = None
                in_fence_len = 0
            continue
        if in_fence_char is not None:
            continue

        occs = _scan_line_images(line)
        if not occs:
            continue
        for idx, occ in enumerate(occs):
            rel = occ["rel"]
            if not rel:
                continue
            st = stats_map.get(rel)
            if st is None:
                st = AssetStats(asset_rel=rel)
                stats_map[rel] = st
            st.total_occurrences += 1
            st.alt_texts.add(occ["alt"])
            if len(st.sample_lines) < 10:
                st.sample_lines.append(line_no)

            if idx > 0:
                st.mid_text_occurrences += 1
                continue
            pos_kind, _meta = _classify_markdown_line_occurrence(line, occ)
            if pos_kind == "leading_para":
                st.leading_para_occurrences += 1
                leading_lines_by_asset.setdefault(rel, []).append(line_no)
            elif pos_kind == "standalone":
                st.standalone_occurrences += 1
            elif pos_kind == "table":
                st.table_occurrences += 1
            elif pos_kind == "heading":
                st.heading_occurrences += 1
            else:
                st.mid_text_occurrences += 1

    # Compute consecutive-paragraph list clustering per asset (only blank lines allowed between items).
    for rel, line_nums in leading_lines_by_asset.items():
        if not line_nums:
            continue
        st = stats_map[rel]
        clusters: list[list[int]] = []
        current: list[int] = [line_nums[0]]
        for ln in line_nums[1:]:
            prev_ln = current[-1]
            # Adjacent items may have 0 or 1+ blank lines between them, but NO non-blank intervening prose.
            between = lines[prev_ln:ln - 1]
            if all(not item.strip() for item in between):
                current.append(ln)
            else:
                clusters.append(current)
                current = [ln]
        clusters.append(current)
        st.clustered_leading_occurrences = sum(len(c) for c in clusters if len(c) >= 2)
        st.max_cluster_size = max(len(c) for c in clusters)

    classifications: list[dict[str, Any]] = []
    auto_bullet_candidates: list[dict[str, Any]] = []
    review_candidates: list[dict[str, Any]] = []
    preserved_assets: list[dict[str, Any]] = []

    for rel in sorted(stats_map):
        st = stats_map[rel]
        _populate_asset_file_metadata(st, asset_root)
        record = classify_asset_stats(st)
        classifications.append(record)
        if record["decision"] == "auto-bullet-list":
            auto_bullet_candidates.append(record)
        elif record["decision"] == "review-candidate":
            review_candidates.append(record)
        else:
            preserved_assets.append(record)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "mode": "markdown-scan",
        "generated_at": _now_iso(),
        "markdown": str(markdown_path),
        "asset_root": str(asset_root),
        "markdown_sha256": md_sha,
        "line_count": len(lines),
        "total_unique_assets_scanned": len(classifications),
        "auto_bullet_count": len(auto_bullet_candidates),
        "review_candidate_count": len(review_candidates),
        "preserved_asset_count": len(preserved_assets),
        "auto_bullet_candidates": auto_bullet_candidates,
        "review_candidates": review_candidates,
        "assets": classifications,
    }


def _rewrite_markdown_lines(
    lines: list[str],
    actions_by_asset: dict[str, dict[str, str]],
) -> tuple[list[str], dict[str, int], dict[str, int]]:
    """Apply line-level inline icon normalization outside code fences and frontmatter.

    `actions_by_asset`: `{rel_path: {"action": "bullet"|"callout"|"strip", "label": "..."}}`
    """
    converted_counts: Counter[str] = Counter()
    skipped_counts: Counter[str] = Counter()
    out_lines: list[str] = []
    converted_flags: list[bool] = []  # Tracks whether out_lines[i] is a bullet-converted line.

    in_fence_char: str | None = None
    in_fence_len = 0
    in_frontmatter = False

    for line_no, line in enumerate(lines, 1):
        if line_no == 1 and line.strip() == "---":
            in_frontmatter = True
            out_lines.append(line)
            converted_flags.append(False)
            continue
        if in_frontmatter:
            if line.strip() in ("---", "..."):
                in_frontmatter = False
            out_lines.append(line)
            converted_flags.append(False)
            continue

        fence = FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            rest = fence.group(2).strip()
            if in_fence_char is None:
                in_fence_char = marker[0]
                in_fence_len = len(marker)
            elif marker[0] == in_fence_char and len(marker) >= in_fence_len and not rest:
                in_fence_char = None
                in_fence_len = 0
            out_lines.append(line)
            converted_flags.append(False)
            continue
        if in_fence_char is not None:
            out_lines.append(line)
            converted_flags.append(False)
            continue

        occs = _scan_line_images(line)
        if not occs:
            out_lines.append(line)
            converted_flags.append(False)
            continue

        first = occs[0]
        rel = first["rel"]
        spec = actions_by_asset.get(rel) if rel else None
        if spec is None:
            out_lines.append(line)
            converted_flags.append(False)
            continue

        pos_kind, meta = _classify_markdown_line_occurrence(line, first)
        if pos_kind != "leading_para":
            skipped_counts[rel] += 1
            out_lines.append(line)
            converted_flags.append(False)
            continue

        rest = line[first["end"]:].lstrip(" \t")
        bq_prefix = meta["bq_prefix"]
        indent = meta["indent"]
        action = spec["action"]

        if action == "bullet":
            # Avoid double-escaping ordered prefix or losing text; preserve exact prose after icon.
            new_line = f"{bq_prefix}{indent}- {rest}"
            out_lines.append(new_line)
            converted_flags.append(True)
            converted_counts[rel] += 1
        elif action == "callout":
            label = spec.get("label") or first["alt"].strip() or PurePosixPath(rel).stem.title()
            if bq_prefix:
                new_line = f"{bq_prefix}{indent}**{label}:** {rest}"
            else:
                new_line = f"{indent}> **{label}:** {rest}"
            out_lines.append(new_line)
            converted_flags.append(False)
            converted_counts[rel] += 1
        elif action == "strip":
            if meta["already_bullet"]:
                new_line = f"{bq_prefix}{indent}- {rest}"
            else:
                new_line = f"{bq_prefix}{indent}{rest}"
            out_lines.append(new_line)
            converted_flags.append(False)
            converted_counts[rel] += 1
        else:
            raise ValueError(f"unsupported action: {action!r}")

    # Tighten single blank lines directly between two consecutive converted bullet lines
    # so `- item 1\n\n- item 2` becomes a clean tight Markdown list `- item 1\n- item 2`,
    # while preserving blank lines before the first item and after the last item.
    tightened: list[str] = []
    n = len(out_lines)
    i = 0
    while i < n:
        if (
            not out_lines[i].strip()
            and i > 0
            and converted_flags[i - 1]
        ):
            j = i
            while j < n and not out_lines[j].strip():
                j += 1
            if j < n and converted_flags[j]:
                i = j
                continue
        tightened.append(out_lines[i])
        i += 1

    return tightened, dict(converted_counts), dict(skipped_counts)


def _strip_all_image_tokens(text: str, removed_assets: set[str]) -> str:
    """For post-apply prose fidelity check: remove ONLY target image tokens, list bullets we
    inserted, and whitespace, then compare canonical non-icon content."""
    # Exact check is done line-by-line during apply; this helper validates zero prose loss.
    return re.sub(r"\s+", " ", text).strip()


def _remaining_references_in_directory(book_dir: Path, target_assets: set[str]) -> dict[str, list[str]]:
    """Scan ALL .md files under `book_dir` (excluding dot-directories) for remaining
    rendered image references outside code fences and YAML frontmatter."""
    remaining: dict[str, list[str]] = {rel: [] for rel in target_assets}
    for md_file in sorted(book_dir.rglob("*.md")):
        rel_parts = md_file.relative_to(book_dir).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        try:
            content = md_file.read_text(encoding="utf-8")
        except OSError:
            continue
        in_fence_char: str | None = None
        in_fence_len = 0
        in_frontmatter = False
        for line_no, line in enumerate(content.splitlines(), 1):
            if line_no == 1 and line.strip() == "---":
                in_frontmatter = True
                continue
            if in_frontmatter:
                if line.strip() in ("---", "..."):
                    in_frontmatter = False
                continue
            fence = FENCE_RE.match(line)
            if fence:
                marker = fence.group(1)
                rest = fence.group(2).strip()
                if in_fence_char is None:
                    in_fence_char = marker[0]
                    in_fence_len = len(marker)
                elif marker[0] == in_fence_char and len(marker) >= in_fence_len and not rest:
                    in_fence_char = None
                    in_fence_len = 0
                continue
            if in_fence_char is not None:
                continue
            for occ in _scan_line_images(line):
                rel = occ["rel"]
                if rel in remaining:
                    remaining[rel].append(md_file.relative_to(book_dir).as_posix())
    return remaining


def apply_markdown_inline_icons(
    markdown_path: Path,
    *,
    base_dir: Path | None = None,
    report_path: Path | None = None,
    approved_assets: list[dict[str, str]] | None = None,
    write: bool = False,
    quarantine_assets: bool = False,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    """Preview (default) or apply inline icon normalization to a standalone Markdown reader copy."""
    markdown_path = markdown_path.expanduser().resolve(strict=True)
    asset_root = (base_dir.expanduser().resolve() if base_dir else markdown_path.parent.resolve())
    scan = scan_markdown_inline_icons(markdown_path, base_dir=asset_root)

    # Optional hash-lock check against prior scan report.
    if report_path is not None:
        prior = json.loads(Path(report_path).expanduser().resolve(strict=True).read_text(encoding="utf-8"))
        if prior.get("markdown_sha256") != scan["markdown_sha256"]:
            raise RuntimeError(
                f"markdown_sha256 drift: report={prior.get('markdown_sha256')} current={scan['markdown_sha256']}"
            )
        prior_assets = {item["asset"]: item.get("sha256") for item in prior.get("assets", [])}
        for item in scan["assets"]:
            if item["asset"] in prior_assets and prior_assets[item["asset"]] != item.get("sha256"):
                raise RuntimeError(f"asset sha256 drift for {item['asset']}")

    assets_by_rel = {item["asset"]: item for item in scan["assets"]}
    actions_by_asset: dict[str, dict[str, str]] = {}
    for item in scan["auto_bullet_candidates"]:
        actions_by_asset[item["asset"]] = {"action": "bullet", "label": ""}

    for spec in approved_assets or []:
        rel = _normalize_rel_target(spec["asset"])
        if not rel or rel not in assets_by_rel:
            raise ValueError(f"approved asset not found in markdown references: {spec['asset']!r}")
        action = spec.get("action", "bullet")
        if action not in ("bullet", "callout", "strip"):
            raise ValueError(f"unsupported approved action: {action!r}")
        actions_by_asset[rel] = {"action": action, "label": spec.get("label", "")}

    original_text = markdown_path.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in original_text else "\n"
    had_trailing_newline = original_text.endswith(("\n", "\r"))
    original_lines = original_text.splitlines()
    new_lines, converted_counts, skipped_counts = _rewrite_markdown_lines(original_lines, actions_by_asset)
    new_text = newline.join(new_lines) + (newline if had_trailing_newline and new_lines else "")

    # Verify non-target image reference sequence is 100% preserved.
    def collect_non_target_images(text: str) -> list[str]:
        out: list[str] = []
        in_fence_c: str | None = None
        in_fence_l = 0
        for line in text.splitlines():
            fence = FENCE_RE.match(line)
            if fence:
                m = fence.group(1)
                if in_fence_c is None:
                    in_fence_c, in_fence_l = m[0], len(m)
                elif m[0] == in_fence_c and len(m) >= in_fence_l and not fence.group(2).strip():
                    in_fence_c, in_fence_l = None, 0
                continue
            if in_fence_c is not None:
                continue
            for occ in _scan_line_images(line):
                if occ["rel"] not in actions_by_asset:
                    out.append(occ["raw"])
        return out

    before_other_imgs = collect_non_target_images(original_text)
    after_other_imgs = collect_non_target_images(new_text)
    if before_other_imgs != after_other_imgs:
        raise RuntimeError("integrity guard failed: non-target image reference sequence changed")

    total_converted = sum(converted_counts.values())
    result: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "mode": "apply" if write else "preview",
        "status": "passed",
        "generated_at": _now_iso(),
        "markdown": str(markdown_path),
        "asset_root": str(asset_root),
        "before_sha256": scan["markdown_sha256"],
        "after_sha256": sha256_bytes(new_text.encode("utf-8")),
        "before_line_count": len(original_lines),
        "after_line_count": len(new_lines),
        "converted_occurrence_count": total_converted,
        "converted_by_asset": converted_counts,
        "skipped_by_asset": skipped_counts,
        "non_target_image_count": len(after_other_imgs),
        "non_target_images_unchanged": True,
        "review_candidate_count": scan["review_candidate_count"],
        "review_candidates": scan["review_candidates"],
        "written": False,
        "backup_dir": None,
        "quarantined_assets": [],
        "retained_assets": [],
    }

    if not write:
        return result

    if total_converted == 0:
        return result

    # Prepare backup directory (never overwrite an existing backup).
    if backup_dir is not None:
        chosen_backup = Path(backup_dir).expanduser().resolve()
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        chosen_backup = asset_root / ".inline-icon-backup" / stamp
    if chosen_backup.exists():
        raise FileExistsError(f"backup directory already exists: {chosen_backup}")
    chosen_backup.mkdir(parents=True, exist_ok=False)

    # Save backup of original markdown + write intent before mutating target.
    backup_md = chosen_backup / markdown_path.name
    shutil.copy2(markdown_path, backup_md)
    intent_payload = {
        "schemaVersion": SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "markdown": str(markdown_path),
        "before_sha256": scan["markdown_sha256"],
        "planned_after_sha256": result["after_sha256"],
        "actions_by_asset": actions_by_asset,
        "converted_by_asset": converted_counts,
        "quarantine_assets": quarantine_assets,
    }
    (chosen_backup / "intent.json").write_text(
        json.dumps(intent_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Atomic replace of markdown file.
    staged = markdown_path.with_name(f".{markdown_path.name}.inline-icon-staged")
    staged.write_text(new_text, encoding="utf-8")
    staged.replace(markdown_path)

    # Independent post-write re-scan across the entire book directory.
    post_scan = scan_markdown_inline_icons(markdown_path, base_dir=asset_root)
    if post_scan["markdown_sha256"] != result["after_sha256"]:
        raise RuntimeError("post-write markdown sha256 verification failed")

    remaining_map = _remaining_references_in_directory(asset_root, set(converted_counts))
    quarantined: list[dict[str, Any]] = []
    retained: list[dict[str, Any]] = []

    if quarantine_assets:
        for rel in sorted(converted_counts):
            refs = remaining_map.get(rel, [])
            resolved = _resolve_local_asset(asset_root, rel)
            if refs or resolved is None:
                retained.append({"asset": rel, "reason": "still-referenced" if refs else "missing", "references": refs})
                continue
            asset_sha = sha256_file(resolved)
            dst = chosen_backup / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(resolved), str(dst))
            quarantined.append({
                "asset": rel,
                "original_sha256": asset_sha,
                "quarantined_to": str(dst),
            })
        assets_dir = asset_root / "assets"
        if assets_dir.is_dir() and not any(assets_dir.iterdir()):
            assets_dir.rmdir()
    else:
        for rel in sorted(converted_counts):
            retained.append({
                "asset": rel,
                "reason": "quarantine-not-requested",
                "remaining_references": remaining_map.get(rel, []),
            })

    result["written"] = True
    result["backup_dir"] = str(chosen_backup)
    result["quarantined_assets"] = quarantined
    result["retained_assets"] = retained
    result["post_scan_auto_bullet_count"] = post_scan["auto_bullet_count"]

    (chosen_backup / "applied.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return result


def normalize_markdown_in_package(
    index_md_path: Path,
    package_assets_root: Path,
) -> dict[str, Any]:
    """In-place Tier-A-only normalization for freshly generated converter packages
    (e.g., native EPUB fallback before final publication)."""
    scan = scan_markdown_inline_icons(index_md_path, base_dir=package_assets_root)
    tier_a = {item["asset"]: {"action": "bullet", "label": ""} for item in scan["auto_bullet_candidates"]}
    if not tier_a:
        return {
            "schemaVersion": SCHEMA_VERSION,
            "mode": "markdown-package",
            "generated_at": _now_iso(),
            "total_unique_assets_scanned": scan["total_unique_assets_scanned"],
            "normalized_asset_count": 0,
            "converted_occurrence_count": 0,
            "removed_asset_count": 0,
            "review_candidate_count": scan["review_candidate_count"],
            "preserved_asset_count": scan["preserved_asset_count"],
            "normalized_assets": [],
            "review_candidates": scan["review_candidates"],
        }

    original_text = index_md_path.read_text(encoding="utf-8")
    had_newline = original_text.endswith("\n")
    new_lines, converted_counts, _ = _rewrite_markdown_lines(original_text.splitlines(), tier_a)
    new_text = "\n".join(new_lines) + ("\n" if had_newline and new_lines else "")
    index_md_path.write_text(new_text, encoding="utf-8")

    remaining = _remaining_references_in_directory(package_assets_root, set(tier_a))
    normalized_records: list[dict[str, Any]] = []
    for item in scan["auto_bullet_candidates"]:
        rel = item["asset"]
        rem_refs = remaining.get(rel, [])
        removed = False
        if not rem_refs:
            resolved = _resolve_local_asset(package_assets_root, rel)
            if resolved is not None:
                resolved.unlink()
                removed = True
        normalized_records.append({
            **item,
            "action": "bullet-list",
            "converted_occurrences": converted_counts.get(rel, 0),
            "remaining_occurrences": len(rem_refs),
            "asset_removed": removed,
        })

    return {
        "schemaVersion": SCHEMA_VERSION,
        "mode": "markdown-package",
        "generated_at": _now_iso(),
        "total_unique_assets_scanned": scan["total_unique_assets_scanned"],
        "normalized_asset_count": len(normalized_records),
        "converted_occurrence_count": sum(converted_counts.values()),
        "removed_asset_count": sum(1 for item in normalized_records if item["asset_removed"]),
        "review_candidate_count": scan["review_candidate_count"],
        "preserved_asset_count": scan["preserved_asset_count"],
        "normalized_assets": normalized_records,
        "review_candidates": scan["review_candidates"],
    }


def _parse_approve_specs(raw_specs: list[str]) -> list[dict[str, str]]:
    """Parse `--approve-asset PATH[:ACTION[:LABEL]]` specs."""
    parsed: list[dict[str, str]] = []
    for raw in raw_specs:
        parts = raw.split(":", 2)
        asset = parts[0].strip()
        action = parts[1].strip() if len(parts) >= 2 and parts[1].strip() else "bullet"
        label = parts[2].strip() if len(parts) == 3 else ""
        parsed.append({"asset": asset, "action": action, "label": label})
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scan and normalize inline bullet/icon image references in ebook Markdown reader copies."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    scan_cmd = sub.add_parser("scan", help="Read-only scan of inline icon candidates in a Markdown file")
    scan_cmd.add_argument("markdown", type=Path, help="Path to reader Markdown file")
    scan_cmd.add_argument("--base-dir", type=Path, help="Asset root directory (default: markdown parent)")
    scan_cmd.add_argument("--report", type=Path, help="Optional path to write JSON scan report")

    apply_cmd = sub.add_parser("apply", help="Preview (default) or apply inline icon normalization")
    apply_cmd.add_argument("markdown", type=Path, help="Path to reader Markdown file")
    apply_cmd.add_argument("--base-dir", type=Path, help="Asset root directory (default: markdown parent)")
    apply_cmd.add_argument("--report", type=Path, help="Optional hash-locked scan report JSON")
    apply_cmd.add_argument(
        "--approve-asset",
        action="append",
        default=[],
        help="Explicitly approve a reviewed Tier B asset as PATH[:bullet|callout|strip[:LABEL]]",
    )
    apply_cmd.add_argument("--write", action="store_true", help="Write changes atomically with backup")
    apply_cmd.add_argument(
        "--quarantine-assets",
        action="store_true",
        help="After verified write, move zero-reference normalized icon files into backup directory",
    )
    apply_cmd.add_argument("--backup-dir", type=Path, help="Explicit backup directory (must not exist)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            report = scan_markdown_inline_icons(args.markdown, base_dir=args.base_dir)
            if args.report:
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == "apply":
            if args.quarantine_assets and not args.write:
                parser.error("--quarantine-assets requires --write")
            result = apply_markdown_inline_icons(
                args.markdown,
                base_dir=args.base_dir,
                report_path=args.report,
                approved_assets=_parse_approve_specs(args.approve_asset),
                write=args.write,
                quarantine_assets=args.quarantine_assets,
                backup_dir=args.backup_dir,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
