from __future__ import annotations

import codecs
import json
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "adapters" / "markdown_image_link_cleanup.py"


def _run_cli(source: Path, *args: str, status: str, removed_count: int) -> dict:
    result = subprocess.run(
        [sys.executable, str(CLI), "--source", str(source), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=20,
    )
    assert result.returncode == (2 if status == "failed" else 0), (
        result.stdout,
        result.stderr,
    )
    report = json.loads(result.stdout)
    assert report["status"] == status
    assert report["removed_count"] == removed_count
    assert isinstance(report["files"], list)
    return report


def _references(report: dict, source: Path) -> list[dict]:
    (file_report,) = report["files"]
    assert Path(file_report["path"]).name == source.name
    references = file_report["references"]
    assert isinstance(references, list)
    for reference in references:
        assert isinstance(reference["line"], int) and reference["line"] > 0
        assert isinstance(reference["target"], str) and reference["target"]
        assert reference["action"] in {"remove", "keep"}
        assert isinstance(reference["reason"], str) and reference["reason"].strip()
    return references


def _backup(source: Path) -> Path:
    return source.with_name(source.name + ".image-links.bak")


def test_t1_extracts_images_without_touching_excluded_markdown(tmp_path: Path):
    source = tmp_path / "book.md"
    markdown = r"""---
title: "![meta](assets/meta.png)"
---

正文 ![angle](<assets/with space.png> "title") 图注
[![escaped-path](assets/a\(b\).png)](chapter.md)
![full][shared] ![folded][] ![shortcut]
[ordinary][shared] [普通链接](assets/link.png)

[shared]: assets/shared.png "also used by a link"
[folded]: assets/folded.png
[shortcut]: assets/shortcut.png

`![inline-code](assets/inline-code.png)`

```markdown
![fenced-code](assets/fenced-code.png)
```

    ![indented-code](assets/indented-code.png)

<!--
![comment](assets/comment.png)
-->
<img src="assets/html.png">
![[assets/obsidian.png]]
\![escaped-bang](assets/escaped-bang.png)
![unresolved][undefined-label]
![unclosed](assets/unclosed.png
"""
    source.write_bytes(markdown.encode("utf-8"))
    images = (
        '![angle](<assets/with space.png> "title")',
        r"![escaped-path](assets/a\(b\).png)",
        "![full][shared]",
        "![folded][]",
        "![shortcut]",
    )

    report = _run_cli(source, "--apply", status="applied", removed_count=len(images))

    removed = [ref for ref in _references(report, source) if ref["action"] == "remove"]
    assert sorted(ref["line"] for ref in removed) == sorted(
        markdown.count("\n", 0, markdown.index(image)) + 1 for image in images
    )
    assert {ref["target"] for ref in removed} >= {
        "assets/shared.png",
        "assets/folded.png",
        "assets/shortcut.png",
    }
    expected = markdown
    for image in images:
        expected = expected.replace(image, "")
    assert source.read_bytes() == expected.encode("utf-8")


def test_t2_recursive_missing_respects_root_and_all_removes_kept_images(tmp_path: Path):
    reader = tmp_path / "reader"
    source = reader / "chapter" / "book.md"
    assets = source.parent / "assets"
    assets.mkdir(parents=True)
    (source.parent / "empty-assets").mkdir()
    (assets / "directory.png").mkdir()
    (reader / "assets").mkdir()
    shared = tmp_path / "shared"
    shared.mkdir()
    images = (assets / "cat photo.png", reader / "assets" / "parent.png", shared / "sibling.png")
    for image in images:
        image.write_bytes(b"image fixture")

    cases = [  # target, default collection root action, explicit wider root action
        ("absent/one.png", "remove", "remove"),
        ("absent/two.png", "remove", "remove"),
        ("empty-assets/one.png", "remove", "remove"),
        ("assets/missing.png", "remove", "remove"),
        ("assets/directory.png", "remove", "remove"),
        ("assets/cat%20photo.png?v=1#figure", "keep", "keep"),
        ("../assets/parent.png", "keep", "keep"),
        ("../../shared/sibling.png", "keep", "keep"),
        ("../../shared/missing.png", "keep", "remove"),
        ("https://example.invalid/remote.png", "keep", "keep"),
        (f"<{shared / 'missing.png'}>", "keep", "keep"),
    ]
    original = "".join(f"![image]({target})\n" for target, _, _ in cases).encode("utf-8")
    source.write_bytes(original)

    _run_cli(reader, "--apply", status="failed", removed_count=0)
    assert source.read_bytes() == original
    assert not _backup(source).exists()

    for action_column, root_args in ((1, ()), (2, ("--root", str(tmp_path)))):
        expected = [(line, case[action_column]) for line, case in enumerate(cases, 1)]
        report = _run_cli(
            reader,
            "--recursive",
            *root_args,
            status="preview",
            removed_count=sum(action == "remove" for _, action in expected),
        )
        actions = [(ref["line"], ref["action"]) for ref in _references(report, source)]
        assert sorted(actions) == expected

    report = _run_cli(
        reader, "--recursive", "--mode", "all", "--apply", status="applied", removed_count=len(cases)
    )
    actions = [(ref["line"], ref["action"]) for ref in _references(report, source)]
    assert sorted(actions) == [(line, "remove") for line in range(1, len(cases) + 1)]
    assert source.read_bytes() == b"\n" * len(cases)
    assert all(image.read_bytes() == b"image fixture" for image in images)


def test_t3_preview_backup_and_reapply_preserve_bytes(tmp_path: Path):
    source = tmp_path / "book.md"
    backup = _backup(source)
    image = tmp_path / "present.png"
    image_bytes = b"\x89PNG\r\n\x1a\nfixture"
    image.write_bytes(image_bytes)
    markdown = "# 图例\r\n\r\n![keep](present.png)\r\n图注 ![remove](gone.png) 结尾"
    original = codecs.BOM_UTF8 + markdown.encode("utf-8")
    expected = original.replace(b"![remove](gone.png)", b"")
    source.write_bytes(original)

    preview = _run_cli(source, status="preview", removed_count=1)
    actions = [(ref["line"], ref["target"], ref["action"]) for ref in _references(preview, source)]
    assert sorted(actions) == [(3, "present.png", "keep"), (4, "gone.png", "remove")]
    assert source.read_bytes() == original
    assert not backup.exists()
    assert image.read_bytes() == image_bytes

    _run_cli(source, "--apply", status="applied", removed_count=1)
    assert source.read_bytes() == expected
    assert backup.read_bytes() == original
    assert image.read_bytes() == image_bytes

    _run_cli(source, "--apply", status="applied", removed_count=0)
    assert source.read_bytes() == expected
    assert backup.read_bytes() == original
    assert image.read_bytes() == image_bytes


def test_t3_existing_backup_is_never_overwritten(tmp_path: Path):
    source = tmp_path / "book.md"
    backup = _backup(source)
    original = b"![missing](gone.png)\n"
    previous_backup = b"An earlier copy of the book.\n"
    source.write_bytes(original)
    backup.write_bytes(previous_backup)

    _run_cli(source, "--apply", status="failed", removed_count=0)

    assert source.read_bytes() == original
    assert backup.read_bytes() == previous_backup


def test_literal_image_syntax_in_link_title_and_nested_fence_is_not_removed(tmp_path: Path):
    source = tmp_path / "book.md"
    kept = (
        '普通 [链接](chapter.md "![标题示例](title.png)") 和 <img title="![图例](html.png)">\n\n'
        '\x60\x60\x60text\n> \x60\x60\x60\n![代码](example.png)\n\x60\x60\x60\n\n'
        '> \x60\x60\x60text\n> ![引用代码](quote.png)\n> \x60\x60\x60\n\n'
        '[ref]: chapter.md\n  "![延续的标题](literal.png)"\n\n'
        '这段里下一行不是引用定义\n[not-a-def]: path.png\n\n![not-a-def]\n\n'
    )
    source.write_text(kept + "![缺图](missing.png)\n", encoding="utf-8")

    _run_cli(source, "--apply", status="applied", removed_count=1)

    assert source.read_bytes() == (kept + "\n").encode("utf-8")


@pytest.mark.parametrize("mode", ("missing", "all"))
def test_multiline_images_stay_intact_including_nested_alt_and_title(tmp_path: Path, mode: str):
    source = tmp_path / "book.md"
    kept = (
        '![上行 alt\n下行 alt](missing.png)\n\n'
        '![外层\n![内层](nested.png)](outer.png)\n\n'
        '![外层](outer.png "标题\n![标题示例](literal.png)")\n\n'
        '![外层 [链接](chapter.md "](literal.png)\n仍在标题中")](outer.png)\n\n'
        '![换行目标](\n  outer.png\n)\n\n'
        '![引用图\n![内层](nested.png)][ref]\n\n'
        '![换行标签][long\nlabel]\n\n'
        '[ref]: missing.png\n[long label]: missing.png\n\n'
    )
    removed = '![**不是正文的替代文字**](missing.png)'
    original = kept + f'正文 [{removed}](chapter.md)，图注留在正文。\n'
    expected = kept + '正文 [](chapter.md)，图注留在正文。\n'
    source.write_bytes(original.encode())

    report = _run_cli(source, "--mode", mode, "--apply", status="applied", removed_count=1)

    assert [(ref["line"], ref["target"]) for ref in _references(report, source)] == [
        (kept.count("\n") + 1, "missing.png"),
    ]
    assert source.read_bytes() == expected.encode()
    assert _backup(source).read_bytes() == original.encode()


@pytest.mark.parametrize("eol", ("\n", "\r\n", "\r"), ids=("LF", "CRLF", "CR"))
def test_only_closed_link_titles_protect_image_like_text(tmp_path: Path, eol: str):
    source = tmp_path / "book.md"
    original = (
        '[![可清理的链接标签](label.png)](chapter.md "标题\n'
        '![标题文字](literal.png) 结尾") ![同一行的真图](after.png)\n\n'
        '[链接](chapter.md\n    "缩进标题\n![标题文字](literal.png)")\n\n'
        '> [链接](chapter.md\n> "引用内标题\n> ![标题文字](literal.png)"\n> )\n\n'
        '普通文本 ](chapter.md "不是链接\n![真图](no-link.png)")\n\n'
        '[未闭合的标题](chapter.md "未闭合\n![真图](unclosed.png)\n\n'
        '![空行后的真图](after-blank.png)\n'
    )
    removed = {
        '![可清理的链接标签](label.png)': 'label.png',
        '![同一行的真图](after.png)': 'after.png',
        '![真图](no-link.png)': 'no-link.png',
        '![真图](unclosed.png)': 'unclosed.png',
        '![空行后的真图](after-blank.png)': 'after-blank.png',
    }
    expected = original
    for image in removed:
        expected = expected.replace(image, "")
    source.write_bytes(original.replace("\n", eol).encode())

    report = _run_cli(source, "--mode", "all", "--apply", status="applied", removed_count=len(removed))

    assert [(ref["line"], ref["target"]) for ref in _references(report, source)] == [
        (original.count("\n", 0, original.index(image)) + 1, target) for image, target in removed.items()
    ]
    assert source.read_bytes() == expected.replace("\n", eol).encode()


def test_brackets_in_link_title_cannot_truncate_an_enclosing_image(tmp_path: Path):
    source = tmp_path / "book.md"
    image = '![说明 [示例](chapter.md "](literal.png)")](actual.png)'
    (tmp_path / "actual.png").touch()
    source.write_bytes(f"前文 {image} 后文\n".encode())

    preview = _run_cli(source, status="preview", removed_count=0)
    assert [(ref["target"], ref["action"]) for ref in _references(preview, source)] == [("actual.png", "keep")]
    _run_cli(source, "--mode", "all", "--apply", status="applied", removed_count=1)
    assert source.read_bytes() == "前文  后文\n".encode()


def test_multiline_reference_definitions_are_protected_not_removal_evidence(tmp_path: Path):
    source = tmp_path / "book.md"
    kept = (
        '[same]: chapter.md "标题\n![标题文字](literal.png)"\n'
        '[next]: chapter.md\n  \'另起一行\n![标题文字](literal.png)\'\n'
        '[destination]:\n  chapter.md "标题\n![标题文字](literal.png)"\n'
        '[same]: missing.png\n\n'
        '[链接][same] ![same] ![next] ![destination]\n\n'
        '> 引用段落\n[not-a-def]: missing.png\n\n![not-a-def]\n\n'
        '<!-- comment -->\n[single]: missing.png\n\n'
    )
    source.write_bytes((kept + '![single]\n').encode())

    report = _run_cli(source, "--mode", "all", "--apply", status="applied", removed_count=1)

    assert [ref["target"] for ref in _references(report, source)] == ["missing.png"]
    assert source.read_bytes() == (kept + "\n").encode()


@pytest.mark.parametrize("mode", ("missing", "all"))
def test_recognized_html_attributes_and_wiki_embeds_are_opaque(tmp_path: Path, mode: str):
    source = tmp_path / "book.md"
    original = (
        '<img src="keep.png" alt="![形似图片](literal.png)"> ![真图](after-html.png)\n\n'
        '见 <img\n alt="\x60![HTML 属性](literal.png)\x60 <!-- 属性文字 -->" src="keep.png">\n\n'
        '![说明 <i title="](literal.png)">不截断</i>](keep.png)\n\n'
        '![[keep.png|300]] ![[keep.png]](说明) ![[note|![嵌入文字](literal.png)]]\n'
        '[[note|![别名文字](literal.png)]] \\![[note|![别名文字](literal.png)]] ![真图](after-wiki.png)\n\n'
        '![[未闭合的嵌入 ![真图](after-open.png)\n\n'
        '![[配对括号] 后接文字](ordinary.png) ![尖括号](<file [1].png>)\n'
    )
    removed = (
        '![真图](after-wiki.png)', '![真图](after-open.png)',
        '![[配对括号] 后接文字](ordinary.png)', '![尖括号](<file [1].png>)',
    )
    expected = original
    for image in removed:
        expected = expected.replace(image, "")
    source.write_bytes(original.encode())

    report = _run_cli(source, "--mode", mode, "--apply", status="applied", removed_count=len(removed))

    assert source.read_bytes() == expected.encode()
    # Deleting this genuine image would turn its neighboring inline HTML into a raw block.
    assert ("after-html.png", "structure-risk") in {
        (ref["target"], ref["reason"]) for ref in _references(report, source)
    }


def test_local_paths_only_decode_valid_escapes_and_never_follow_out_of_root(tmp_path: Path):
    root = tmp_path / "reader"
    root.mkdir()
    (root / '牛 & 熊.png').touch()
    (root / 'literal&copy.png').touch()
    (root / 'literal&amp;.png').touch()
    (root / 'external.png').symlink_to(tmp_path / 'unavailable.png')
    (root / 'external-dir').symlink_to(tmp_path / 'unavailable-directory', target_is_directory=True)
    source = root / 'book.md'
    source.write_text(
        '![a](<%E7%89%9B &amp; %E7%86%8A.png>)\n'
        '![b](literal&copy.png)\n'
        '![c](literal\\&amp;.png)\n'
        '![d](external.png)\n'
        '![e](external-dir/page.png)\n'
        '![f](bad%ZZ.png)\n'
        '![g](missing.png)\n',
        encoding='utf-8',
    )

    report = _run_cli(source, status="preview", removed_count=1)

    assert [ref["reason"] for ref in _references(report, source)] == [
        "existing-file", "existing-file", "existing-file", "outside-root",
        "outside-root", "unverified-path", "missing-file",
    ]


def test_apply_refuses_recognizable_asset_package(tmp_path: Path):
    (tmp_path / "manifest.yaml").touch()
    (tmp_path / "reports").mkdir()
    source = tmp_path / "index.md"
    original = b"![original-evidence](assets/missing.png)\n"
    source.write_bytes(original)

    _run_cli(source, status="preview", removed_count=1)
    _run_cli(source, "--apply", status="failed", removed_count=0)

    assert source.read_bytes() == original
    assert not _backup(source).exists()
