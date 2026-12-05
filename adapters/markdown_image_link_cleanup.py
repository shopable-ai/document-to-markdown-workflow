#!/usr/bin/env python3
"""Preview or remove image references from explicitly selected reader Markdown."""
from __future__ import annotations

import argparse
import errno
import json
import os
import re
import stat
import tempfile
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

if __package__:
    from .markdown_image_semantic_guard import image_targets, parse_markdown, semantic_document, source_position
else:
    from markdown_image_semantic_guard import image_targets, parse_markdown, semantic_document, source_position


LINE = re.compile(r"[^\r\n]*(?:\r\n|[\r\n]|$)")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
QUOTE = re.compile(r"(?: {0,3}>[ \t]?)*")
QUOTE_MARKER = re.compile(r" {0,3}>[ \t]?")
LIST_MARKER = re.compile(r" {0,3}(?:[-+*]|\d{1,9}[.)])[ \t]+")
HTML_ATTR = r"""\s+[A-Za-z_:][A-Za-z0-9_.:-]*(?:\s*=\s*(?:[^\s"'=<>\x60\x00]+|'[^'\x00]*'|"[^"\x00]*"))?"""
HTML_TAG = rf"(?:<[A-Za-z][A-Za-z0-9-]*(?:{HTML_ATTR})*\s*/?>|</[A-Za-z][A-Za-z0-9-]*\s*>)"
HTML_STANDALONE = re.compile(HTML_TAG, re.I)
RAW_HTML_BLOCK = re.compile(r" {0,3}<(pre|script|style|textarea|xmp)(?=[\s>])", re.I)
HTML_BLOCK_START = re.compile(
    r" {0,3}</?(?:address|article|aside|blockquote|caption|dd|details|dialog|div|dl|dt|fieldset|"
    r"figcaption|figure|footer|form|h[1-6]|header|hr|li|main|menu|nav|ol|p|section|summary|"
    r"table|tbody|td|th|thead|tr|ul)(?=[ \t/>]|$)", re.I,
)
WIKI_SPAN = r"!?\[\[(?:\\[^\r\n]|[^\\\]\r\n]|\](?!\]))+\]\]"
INLINE_LITERAL = re.compile(
    rf"<!--|<(?P<raw>pre|script|style|textarea|xmp)(?=[\s>])|(?P<tag>{HTML_TAG})|"
    rf"(?P<wiki>{WIKI_SPAN})|\x60+",
    re.I,
)
DEFINITION = re.compile(r" {0,3}\[((?:\\.|[^\[\]\\])+)]\:")
INLINE_TOKEN = re.compile(r"!\[|\]\(")
ATX = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
THEMATIC = re.compile(r" {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
SETEXT = re.compile(r" {0,3}(?:=+|-+)[ \t]*$")
BLOCK_START = re.compile(
    r"(?:#{1,6}|[-+*]|\d{1,9}[.)])(?:[ \t]|$)|>|<|\x60{3,}|~{3,}|[-=_*]{2,}[ \t]*$"
)
IMAGE_LIKE = re.compile(r"!\[|<img(?=[\s/>])", re.I)
NON_RELATIVE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:|^[~/\\]")
MISSING_ERRNOS = {errno.ENOENT, errno.ENOTDIR}
SPACE = " \t"
BREAK = "\r\n"
MASK = "\0"
INDENT = "\1"
GUARDS = MASK + INDENT


def escaped(text: str, pos: int) -> bool:
    start = pos
    while pos > 0 and text[pos - 1] == "\\":
        pos -= 1
    return (start - pos) % 2 != 0


def masked(value: str, marker: str = MASK) -> str:
    return re.sub(r"[^\r\n]", marker, value)


def container_prefix(line: str, *, lists: bool = True) -> tuple[int, int]:
    """Walk quote and list prefixes in either nesting order within a line."""
    pos = quote_depth = 0
    while True:
        if quote := QUOTE_MARKER.match(line, pos):
            quote_depth += 1
            pos = quote.end()
        elif lists and (marker := LIST_MARKER.match(line, pos)):
            pos = marker.end()
        else:
            return pos, quote_depth


def protect_blocks(text: str) -> str:
    lines = [match.group() for match in LINE.finditer(text) if match.group()]
    if lines and lines[0].rstrip("\r\n") == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line.rstrip("\r\n") in {"---", "..."}), None)
        if end is not None:
            lines[: end + 1] = [masked(line) for line in lines[: end + 1]]

    fence = None
    html_block = False
    raw_close = None
    for i, line in enumerate(lines):
        prefix, quote_depth = container_prefix(line, lists=fence is None)
        content = line[prefix:].rstrip(BREAK)
        indent = max(fence[2] - prefix, 0) if fence else 0
        consumed = indent if content.startswith(" " * indent) else 0
        opening = FENCE.fullmatch(content[consumed:])
        if fence is not None:
            lines[i] = masked(line)
            if opening and quote_depth == fence[0]:
                column = prefix + consumed + opening.start(1)
                if column < fence[2]:
                    # A dedented fence opens outside the list rather than
                    # closing the old fence and exposing the new code block.
                    fence = quote_depth, opening[1], 0
                elif opening[1].startswith(fence[1]) and not opening[2].strip():
                    fence = None
        elif raw_close is not None:
            lines[i] = masked(line)
            if raw_close.search(content):
                raw_close = None
        elif raw_open := RAW_HTML_BLOCK.match(content):
            lines[i] = masked(line)
            end_tag = re.compile(rf"</{raw_open[1]}\s*>", re.I)
            if not end_tag.search(content, raw_open.end()):
                raw_close = end_tag
        elif html_block:
            if content.strip(SPACE):
                lines[i] = masked(line)
            else:
                html_block = False
        elif opening and (opening[1][0] != "\x60" or "\x60" not in opening[2]):
            lines[i] = masked(line)
            list_column = prefix if prefix > QUOTE.match(line).end() else 0
            fence = quote_depth, opening[1], list_column
        elif HTML_BLOCK_START.match(content) or (
            not content.startswith(("    ", "\t")) and HTML_STANDALONE.fullmatch(content.strip(SPACE))
        ):
            # Protect literal Markdown-like text in recognizable HTML blocks.
            lines[i] = masked(line)
            html_block = True
        elif content.startswith(("    ", "\t")) or re.match(r" {1,3}\t", content):
            # Don't edit indented lines. A paragraph may nevertheless continue
            # through one of them (e.g. an indented link title).
            lines[i] = line[:prefix] + masked(line[prefix:], INDENT)
    return "".join(lines)


def protect_literals(text: str) -> str:
    """Mask protected text without moving any source offsets."""
    pieces = []
    last = cursor = 0
    while match := INLINE_LITERAL.search(text, cursor):
        cursor = match.end()
        token = match.group()
        if escaped(text, match.start()):
            if match["wiki"] and token.startswith("!"):
                cursor = match.start() + 1  # The bang, not the wiki link, is escaped.
            continue
        if token == "<!--":
            end = text.find("-->", cursor)
            cursor = len(text) if end == -1 else end + 3
        elif tag := match["raw"]:
            end_tag = re.compile(rf"</{tag}\s*>", re.I).search(text, cursor)
            cursor = end_tag.end() if end_tag else len(text)
        elif match["tag"]:
            # Don't parse Markdown literals in attributes. A bracket-free tag
            # can also spell an angle destination; it needs no masking.
            if "[" not in token and "]" not in token:
                continue
        elif not match["wiki"]:
            close = re.compile(rf"(?<!\x60){token}(?!\x60)|(?:\r\n|\r(?!\n)|\n)[ \t\x00\x01]*(?:\r\n?|\n)").search(text, cursor)
            if not close or close.group() != token:
                continue
            cursor = close.end()
        pieces.extend((text[last:match.start()], masked(text[match.start():cursor])))
        last = cursor
    pieces.append(text[last:])
    return "".join(pieces)


def skip_space(line: str, start: int, space: str = SPACE) -> int:
    while start < len(line) and line[start] in space:
        start += 1
    return start


def destination(line: str, start: int, *, inline: bool, multiline: bool = False) -> tuple[str, int] | None:
    """Read a destination and optional title, bounded to the caller's paragraph."""
    space = SPACE + BREAK if multiline else SPACE
    pos = skip_space(line, start, space)
    if line[pos:pos + 1] == "<":
        start = pos = pos + 1
        while pos < len(line) and line[pos] not in GUARDS + BREAK:
            if not escaped(line, pos):
                if line[pos] == ">":
                    break
                if line[pos] == "<":
                    return None
            pos += 1
        if line[pos:pos + 1] != ">":
            return None
        target, pos = line[start:pos], pos + 1
    else:
        start = pos
        depth = 0
        while pos < len(line) and line[pos] not in space:
            char = line[pos]
            if ord(char) < 32 or char in "<>":
                return None
            if char in "()" and not escaped(line, pos):
                if char == ")" and depth == 0:
                    break
                depth += 1 if char == "(" else -1
            pos += 1
        if depth:
            return None
        target = line[start:pos]

    end = skip_space(line, pos)
    tail = skip_space(line, end, space)
    if tail > pos and tail < len(line) and line[tail] in "\"'(":
        close = ")" if line[tail] == "(" else line[tail]
        tail += 1
        while tail < len(line) and line[tail] not in GUARDS:
            if line[tail] == close and not escaped(line, tail):
                break
            if close == ")" and line[tail] == "(" and not escaped(line, tail):
                return None
            tail += 1
        if line[tail:tail + 1] != close:
            return None
        end = skip_space(line, tail + 1)
        tail = skip_space(line, end, space)
    if inline and line[tail:tail + 1] == ")":
        return target, tail + 1
    if not inline and target and (end == len(line) or multiline and line[end] in BREAK):
        return target, end
    return None


def bracket_pairs(screen: str, raw: str) -> tuple[dict[int, int], dict[int, tuple[str, int]]]:
    opens, pairs, tails = [], {}, {}
    ignore_until = 0
    for match in re.finditer(r"[\[\]]", screen):
        pos = match.start()
        if pos < ignore_until or escaped(screen, pos):
            continue
        if match.group() == "[":
            opens.append(pos)
        elif opens:
            pairs[opens.pop()] = pos
            if screen[pos + 1:pos + 2] == "(" and (tail := destination(raw, pos + 2, inline=True, multiline=True)):
                # A bracket in a link's destination or title cannot close an enclosing alt.
                tails[pos] = tail
                ignore_until = tail[1]
    return pairs, tails


def label_key(label: str) -> str:
    return " ".join(label.split()).casefold()


@dataclass(frozen=True)
class Image:
    start: int
    end: int
    line: int
    target: str


def inline_regions(blocked: str) -> Iterator[tuple[int, int]]:
    """Bound inline lookahead by blank, protected and obvious block boundaries."""
    start = end = 0
    depth = None
    for match in LINE.finditer(blocked):
        line = match.group().rstrip(BREAK)
        quote = QUOTE.match(line)
        content = line[quote.end():]
        _, current_depth = container_prefix(line)
        blank = not content.strip(SPACE + MASK) or (
            content.startswith(INDENT) and (start == end or current_depth != depth)
        )
        standalone = ATX.match(content) or THEMATIC.fullmatch(content)
        if blank or standalone or current_depth != depth or LIST_MARKER.match(content):
            if start < end:
                yield start, end
            start = match.start()
        end = match.end()
        depth = current_depth
        if standalone:
            yield start, end
            start = end
        elif blank:
            start = end
    if start < end:
        yield start, end


def index_definitions(
    raw: str, screen: str, definitions: dict[str, tuple[str, bool] | None], starts_block: bool
) -> tuple[str, bool]:
    """Protect definitions; only single-line ones qualify as removal evidence."""
    pieces = []
    skip_until = 0
    for match in LINE.finditer(screen):
        if not match.group() or match.start() < skip_until:
            continue
        line = match.group().rstrip(BREAK)
        prefix, _ = container_prefix(line)
        content = line[prefix:]
        if not content.strip(SPACE + GUARDS):
            starts_block = True
            continue
        if not ((starts_block or prefix) and (definition := DEFINITION.match(content))):
            starts_block = bool(ATX.match(content) or THEMATIC.fullmatch(content) or (not starts_block and SETEXT.fullmatch(content)))
            continue
        pieces.append(screen[skip_until:match.start()])
        skip_until = match.end()
        local = destination(content, definition.end(), inline=False)
        continued = destination(raw, match.start() + prefix + definition.end(), inline=False, multiline=True)
        if continued and continued[1] > match.start() + len(line):
            skip_until = max(skip_until, continued[1])
            entry = (continued[0], False)
        else:
            # A container's definition can shadow a valid top-level duplicate,
            # but its exact binding is not removal evidence in this scanner.
            entry = (local[0], not prefix) if local else None
        # An unsupported first definition must not fall through to a later duplicate.
        if key := label_key(definition[1]):
            definitions.setdefault(key, entry)
        pieces.append(masked(screen[match.start():skip_until]))
    return "".join(pieces) + screen[skip_until:], starts_block


def without_container_markers(raw: str) -> str:
    """Keep source offsets while parsing continuation text inside containers."""
    pieces = []
    for match in LINE.finditer(raw):
        line = match.group()
        prefix, _ = container_prefix(line)
        pieces.append(" " * prefix + line[prefix:])
    return "".join(pieces)


def possible_definition_counts(text: str, screen: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for match in LINE.finditer(screen):
        line = match.group().rstrip(BREAK)
        if INDENT in line and MASK not in line:
            # An indented line can be a container continuation whose definition
            # takes precedence over a top-level one.
            line = text[match.start():match.start() + len(line)]
        prefix, _ = container_prefix(line)
        if definition := DEFINITION.match(line[prefix:].lstrip(SPACE)):
            counts[label_key(definition[1])] += 1
    return counts


def images(text: str) -> list[Image]:
    blocked = protect_blocks(text)
    screen = protect_literals(blocked)
    definition_counts = possible_definition_counts(text, screen)
    line_starts = [match.start() for match in LINE.finditer(blocked) if match.group()]
    definitions = {}
    regions = []
    starts_block = True
    previous_end = 0
    for offset, end in inline_regions(blocked):
        raw = without_container_markers(text[offset:end])
        # A lookahead boundary (e.g. a change in quote depth) doesn't by itself
        # prove that the next line is a standalone definition.
        chunk, starts_block = index_definitions(raw, screen[offset:end], definitions, starts_block or offset > previous_end)
        regions.append((offset, raw, chunk))
        previous_end = end

    found = []
    for offset, raw, chunk in regions:
        pairs, tails = bracket_pairs(chunk, raw)
        ignore_until = 0
        for candidate in INLINE_TOKEN.finditer(chunk):
            start = candidate.start()
            if start < ignore_until or escaped(chunk, start):
                continue
            if candidate.group() != "![":
                if parsed := tails.get(start):
                    # Keep the link label eligible, but never scan its destination or title.
                    ignore_until = parsed[1]
                continue
            end = pairs.get(start + 1)
            if end is None:
                continue
            alt = chunk[start + 2:end]
            after = end + 1
            eligible = True
            if chunk[after:after + 1] == "(":
                parsed = tails.get(end)
                if not parsed:
                    continue
                target, after = parsed
            else:
                label = alt
                if chunk[after:after + 1] == "[":
                    label_end = pairs.get(after)
                    if label_end is None:
                        continue
                    label = chunk[after + 1:label_end] or alt
                    after = label_end + 1
                key = label_key(label)
                if (
                    any(mark in label for mark in "[]" + GUARDS)
                    or definition_counts[key] != 1
                    or not (entry := definitions.get(key))
                ):
                    continue
                target, eligible = entry
            ignore_until = after
            span = chunk[start:after]
            if eligible and not any(char in span for char in BREAK + GUARDS):
                number = bisect_right(line_starts, offset + start)
                found.append(Image(offset + start, offset + after, number, target))
    return found


class AssetLookup:
    """Cache one directory probe per referenced parent, then individual files on demand."""

    def __init__(self, root: Path):
        self.root = root
        self.parents: dict[Path, tuple[Path, str | None]] = {}
        self.files: dict[Path, str] = {}

    def parent_status(self, path: Path) -> tuple[Path, str | None]:
        if path not in self.parents:
            real = path
            try:
                real = path.resolve()
                if not real.is_relative_to(self.root):
                    reason = "outside-root"
                else:
                    reason = None if stat.S_ISDIR(real.stat().st_mode) else "missing-directory"
            except OSError as exc:
                reason = "missing-directory" if exc.errno in MISSING_ERRNOS else "unverified-path"
            except (RuntimeError, ValueError):
                reason = "unverified-path"
            self.parents[path] = real, reason
        return self.parents[path]

    def status(self, base: Path, target: str) -> str:
        if not target:
            return "empty-target"
        if NON_RELATIVE.match(target):
            return "non-local-target"
        path = re.split(r"[?#]", target, maxsplit=1)[0]
        if not path or re.search(r"%(?![0-9a-fA-F]{2})", path):
            return "unverified-path"
        try:
            path = unquote(path, errors="strict")
        except UnicodeError:
            return "unverified-path"
        if NON_RELATIVE.match(path) or "\\" in path or any(ord(char) < 32 for char in path):
            return "unverified-path"
        if Path(path).name in {"", ".."}:
            return "unverified-path"

        candidate = base / path
        parent, reason = self.parent_status(candidate.parent)
        if reason:
            return reason
        candidate = parent / candidate.name
        if candidate not in self.files:
            try:
                real = candidate.resolve()
                if not real.is_relative_to(self.root):
                    reason = "outside-root"
                else:
                    mode = real.stat().st_mode
                    if stat.S_ISREG(mode):
                        reason = "existing-file"
                    else:
                        reason = "not-a-file" if stat.S_ISDIR(mode) else "unverified-path"
            except OSError as exc:
                reason = "missing-file" if exc.errno in MISSING_ERRNOS else "unverified-path"
            except (RuntimeError, ValueError):
                reason = "unverified-path"
            self.files[candidate] = reason
        reason = self.files[candidate]
        return "not-a-file" if reason == "existing-file" and path.endswith("/") else reason


REMOVE_REASONS = {"delete-all", "empty-target", "missing-directory", "missing-file", "not-a-file"}


def selected_files(source: Path, recursive: bool) -> list[Path]:
    if source.is_symlink():
        raise ValueError(f"symbolic-link source is not supported: {source}")
    source = source.resolve(strict=True)
    if source.is_file() and source.suffix.lower() == ".md":
        return [source]
    if not source.is_dir() or not recursive:
        raise ValueError("--source must be a Markdown file, or a directory with --recursive")

    def fail(error: OSError) -> None:
        raise error

    files = []
    for directory, dirs, names in os.walk(source, onerror=fail):
        base = Path(directory)
        dirs[:] = sorted(name for name in dirs if not name.startswith(".") and not (base / name).is_symlink())
        for name in names:
            path = base / name
            if not name.startswith(".") and path.suffix.lower() == ".md" and not path.is_symlink() and path.is_file():
                files.append(path)
    if not files:
        raise ValueError(f"no Markdown files under {source}")
    return sorted(files)


@dataclass
class Plan:
    path: Path
    original: bytes
    updated: bytes
    report: dict

    @property
    def backup(self) -> Path:
        return self.path.with_name(self.path.name + ".image-links.bak")


def exposes_block_syntax(line: re.Match[str], next_line: str, removals: list[Image], content: str) -> bool:
    """Do not let an image deletion expose active syntax at the start of a block."""
    prefix, _ = container_prefix(line.group())
    start = line.start() + prefix
    if content[start:removals[0].start].strip(SPACE):
        return False
    pieces = []
    for image in removals:
        pieces.append(content[start:image.start])
        start = image.end
    pieces.append(content[start:line.end()].rstrip(BREAK))
    remainder = "".join(pieces)
    stripped = remainder.lstrip(SPACE)
    if not stripped:
        # An image-only line replaced by a blank can activate syntax that
        # requires a new paragraph or is bound to the preceding line.
        next_prefix, _ = container_prefix(next_line, lists=False)
        following = next_line[next_prefix:].rstrip(BREAK)
        return bool(
            DEFINITION.match(following.lstrip(SPACE)) or SETEXT.fullmatch(following)
            or following.startswith(("    ", "\t")) or re.match(r" {0,3}\d{1,9}[.)][ \t]", following)
        )
    return bool(stripped and (
        len(remainder) - len(stripped) >= 4 or "\t" in remainder[:len(remainder) - len(stripped)]
        or BLOCK_START.match(stripped) or DEFINITION.match(stripped)
    ))


def unclassified_lines(content: str, recognized: list[Image], line_starts: list[int]) -> list[int]:
    lines = set()
    i = 0
    for match in IMAGE_LIKE.finditer(content):
        while i < len(recognized) and recognized[i].end <= match.start():
            i += 1
        if i == len(recognized) or match.start() < recognized[i].start:
            lines.add(bisect_right(line_starts, match.start()))
    return sorted(lines)


def plan_file(path: Path, lookup: AssetLookup, mode: str) -> Plan:
    original = path.read_bytes()
    encoding = "utf-8-sig" if original.startswith(b"\xef\xbb\xbf") else "utf-8"
    content = original.decode(encoding)
    lines = [match for match in LINE.finditer(content) if match.group()]
    lexical = images(content)
    parsed = parse_markdown(content) if lexical else None
    targets = image_targets(parsed) if parsed is not None else {}
    positions = {
        image: source_position(
            image.line, content[lines[image.line - 1].start():image.start],
            content[lines[image.line - 1].start():image.end],
        )
        for image in lexical
    }
    recognized = [image for image in lexical if positions[image] in targets]
    decisions = []
    by_line: dict[int, list[Image]] = {}
    for image in recognized:
        target = targets[positions[image]]
        reason = "delete-all" if mode == "all" else lookup.status(path.parent, target)
        decisions.append((image, reason))
        if reason in REMOVE_REASONS:
            by_line.setdefault(image.line, []).append(image)
    protected = {
        number for number, removals in by_line.items()
        if exposes_block_syntax(lines[number - 1], lines[number].group() if number < len(lines) else "", removals, content)
    }

    def candidate_text(removals: list[Image]) -> str:
        pieces = []
        cursor = 0
        for image in removals:
            pieces.append(content[cursor:image.start])
            cursor = image.end
        return "".join((*pieces, content[cursor:]))

    groups = [removals for line, removals in by_line.items() if line not in protected]
    approved: list[Image] = []
    updated = content
    verification_budget = 12

    def verify(group: list[list[Image]]) -> None:
        nonlocal approved, updated, verification_budget
        if not group or verification_budget == 0:
            return
        verification_budget -= 1
        trial = approved + [image for line in group for image in line]
        trial_text = candidate_text(trial)
        expected = semantic_document(parsed, {positions[image] for image in trial})
        if expected == semantic_document(parse_markdown(trial_text), set()):
            approved, updated = trial, trial_text
        elif len(group) > 1:
            # Keep safe edits from other lines without retrying without limit.
            middle = len(group) // 2
            verify(group[:middle])
            verify(group[middle:])

    verify(groups)
    removed = set(approved)
    references = []
    for image, reason in decisions:
        target = targets[positions[image]]
        entry = {
            "line": image.line, "target": image.target, "action": "remove" if image in removed else "keep",
            "reason": "structure-risk" if image not in removed and reason in REMOVE_REASONS else reason,
        }
        if target != image.target:
            entry["parser_target"] = target
        references.append(entry)
    report = {
        "path": str(path), "removed_count": len(removed), "references": references, "applied": False,
        "unclassified_image_like_lines": unclassified_lines(content, recognized, [line.start() for line in lines]),
    }
    return Plan(path, original, updated.encode(encoding), report)


def check_source(plan: Plan) -> None:
    if plan.path.resolve(strict=True) != plan.path or plan.path.read_bytes() != plan.original:
        raise ValueError(f"Markdown changed after scanning: {plan.path}")


def check_reader_copy(path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    if any(path.is_relative_to(repository / name) for name in ("runs", "archive", "tests/runs")):
        raise ValueError(f"refusing to write to repository evidence: {path}")
    for parent in path.parents:
        if parent.name in {"page-units", "单页内容"} or (
            (parent / "manifest.yaml").is_file() and any((parent / name).is_dir() for name in ("reports", "page-units"))
        ):
            raise ValueError(f"refusing to write to a page-unit or asset package; use a reader copy: {path}")


def apply_plan(plan: Plan) -> None:
    check_source(plan)
    mode = stat.S_IMODE(plan.path.stat().st_mode)
    backup = plan.backup.open("xb")
    try:
        with backup:
            os.fchmod(backup.fileno(), mode)
            backup.write(plan.original)
            backup.flush()
            os.fsync(backup.fileno())
    except OSError:
        plan.backup.unlink(missing_ok=True)
        raise
    plan.report["backup"] = str(plan.backup)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=plan.path.parent, prefix=".image-link-cleanup-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(plan.updated)
            os.chmod(temporary, mode)
        check_source(plan)
        temporary.replace(plan.path)
        plan.report["applied"] = True
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="reader-copy Markdown file or directory")
    parser.add_argument("--recursive", action="store_true", help="explicitly scan a directory tree")
    parser.add_argument("--root", type=Path, help="override the local image lookup boundary")
    parser.add_argument("--mode", choices=("missing", "all"), default="missing")
    parser.add_argument("--apply", action="store_true", help="write changes with exclusive backups (default: preview)")
    args = parser.parse_args(argv)

    report = {"status": "preview", "mode": args.mode, "files": [], "removed_count": 0}
    try:
        source = args.source.expanduser()
        files = selected_files(source, args.recursive)
        source = source.resolve()
        root = args.root.expanduser().resolve(strict=True) if args.root else (source if source.is_dir() else source.parent)
        if not root.is_dir() or not source.is_relative_to(root):
            raise ValueError("lookup root must be a directory containing the source")
        report["root"] = str(root)
        lookup = AssetLookup(root)
        plans = [plan_file(path, lookup, args.mode) for path in files]
        report["files"] = [plan.report for plan in plans]
        if args.apply:
            changed = [plan for plan in plans if plan.original != plan.updated]
            for plan in changed:
                check_reader_copy(plan.path)
                check_source(plan)
                if plan.backup.exists() or plan.backup.is_symlink():
                    raise FileExistsError(f"backup already exists: {plan.backup}")
            for plan in changed:
                apply_plan(plan)
                report["removed_count"] += plan.report["removed_count"]
            report["status"] = "applied"
        else:
            report["removed_count"] = sum(plan.report["removed_count"] for plan in plans)
    except (OSError, RuntimeError, ValueError) as exc:
        report.update(status="failed", error=str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
