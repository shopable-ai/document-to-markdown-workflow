"""Independent CommonMark confirmation for source-span edits."""
from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Iterator
from itertools import groupby
from typing import Any


SOURCE_POS = re.compile(r"([0-9]+):([0-9]+)-([0-9]+):([0-9]+)")
AST = dict[str, Any]
Position = tuple[int, int, int, int]


def parse_markdown(content: str) -> AST:
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    try:
        result = subprocess.run(
            ["pandoc", "--from=commonmark+sourcepos", "--to=json"], input=content.encode("utf-8"),
            capture_output=True, check=True, timeout=30,
        )
        parsed = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("Pandoc CommonMark source-position verification failed; no edits authorized") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("blocks"), list) or not isinstance(parsed.get("meta"), dict):
        raise ValueError("invalid Pandoc document; no edits authorized")
    return parsed


def source_position(line: int, prefix: str, including_image: str) -> Position:
    return line, len(prefix.expandtabs(4)) + 1, line, len(including_image.expandtabs(4)) + 1


def _image_position(node: AST) -> Position | None:
    attrs = dict(node["c"][0][2])
    match = SOURCE_POS.fullmatch(attrs.get("data-pos", ""))
    return tuple(map(int, match.groups())) if match else None


def image_targets(document: AST) -> dict[Position, str]:
    def walk(value: Any) -> Iterator[tuple[Position, str]]:
        if isinstance(value, list):
            for item in value:
                yield from walk(item)
        elif isinstance(value, dict):
            if value.get("t") == "Image" and (position := _image_position(value)):
                yield position, value["c"][2][0]
            for item in value.values():
                yield from walk(item)

    return dict(walk(document["blocks"]))


def semantic_document(document: AST, removed: set[Position]) -> tuple:
    """Compare non-image AST contents, ignoring source coordinates and paragraph reflow."""

    def is_attr(value: list) -> bool:
        return (
            len(value) == 3 and isinstance(value[0], str)
            and isinstance(value[1], list) and all(isinstance(item, str) for item in value[1])
            and isinstance(value[2], list)
            and all(isinstance(pair, list) and len(pair) == 2 and all(isinstance(item, str) for item in pair) for pair in value[2])
        )

    def sequence(parts: Iterator[tuple]) -> tuple:
        reduced = []
        for tag, items in groupby(parts, key=lambda part: part[0]):
            if tag == "text":
                reduced.append((tag, re.sub(r" +", " ", "".join(data for _, data in items))))
            elif tag == "paragraph":
                inline = []
                for _, data in items:
                    if inline:
                        inline.append(("text", " "))
                    inline.extend(data)
                reduced.append((tag, sequence(iter(inline))))
            else:
                reduced.extend(items)
        if reduced and reduced[0][0] == "text":
            reduced[0] = ("text", reduced[0][1].lstrip(" "))
        if reduced and reduced[-1][0] == "text":
            reduced[-1] = ("text", reduced[-1][1].rstrip(" "))
        return tuple(item for item in reduced if item != ("text", ""))

    def node(value: AST) -> Iterator[tuple]:
        tag, data = value["t"], value.get("c")
        if tag == "Image" and _image_position(value) in removed:
            return
        if tag in {"Span", "Div"} and dict(data[0][2]).get("wrapper") == "1":
            for child in data[1]:
                yield from node(child)
        elif tag in {"Space", "SoftBreak"}:
            yield "text", " "
        elif tag == "Str":
            yield "text", data
        elif tag in {"Plain", "Para"}:
            if paragraph := normalize(data):
                yield "paragraph", paragraph
        else:
            yield tag, normalize(data)

    def normalize(value: Any) -> Any:
        if isinstance(value, dict):
            if "t" in value:
                return sequence(node(value))
            return tuple(sorted((key, normalize(item)) for key, item in value.items()))
        if isinstance(value, list):
            if is_attr(value):
                return value[0], tuple(value[1]), tuple(tuple(pair) for pair in value[2] if pair[0] != "data-pos")
            if all(isinstance(item, dict) and "t" in item for item in value):
                return sequence(part for item in value for part in node(item))
            return tuple(normalize(item) for item in value)
        return value

    return normalize(document["meta"]), normalize(document["blocks"])
