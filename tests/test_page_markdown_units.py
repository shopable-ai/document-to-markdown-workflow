import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters.page_markdown_units import PageUnitError, enforce_stage_gate, main, merge_units, parse_page_selector, split_pages, validate_unit_text


def page_unit(page: int, title: str, image: str) -> str:
    return f"""<!-- page-number: {page} -->
<!-- unit-status: passed -->
<!-- semantic-title: {title} -->
<!-- relation-status: needs-review -->

# {title}

## 正文

还指厂商把相同的生产要素投入到其他行业当中去可以获得的最高收益。

看两者在时间和银子维度为你创造价值的大小来判断.显然追剧在时间和银子维度并不能为你创造价值.

## 列表/图示文字

- 选择A
- 选择B
- 机会
- 成本
- 收益
- 读书
- 追剧

## 表格与公式

实用公式

（所放弃的最佳选择的价值）-（实际选择价值）=（机会成本）

## 解读

看两者在时间和银子维度为你创造价值的大小来判断.显然追剧在时间和银子维度并不能为你创造价值.

## 举例与思考

比如你放弃读书选择追剧，那么你的机会成本为负，为什么为负？

## 模型结构

- 机会成本

## 已确认的关系说明

暂无已确认的关系说明。

## 原始页面图

![原始页面图]({image})

## 待核对项

- 放弃读书可能取得的
- 放弃追剧可能取得
- 的收益（学习、成长、等）
- 是实行“读书”的
- 图示关系：Unknown/needs-review。
"""


def test_page_selector_is_deterministic():
    assert parse_page_selector("5,2-4,4") == [2, 3, 4, 5]


def test_page_selector_supports_large_documents_beyond_100_pages():
    assert parse_page_selector("6-135") == list(range(6, 136))


def test_page_selector_supports_total_pages_marker():
    assert parse_page_selector("6-total_pages", total_pages=135) == list(range(6, 136))


def test_page_selector_requires_total_pages_for_dynamic_marker():
    with pytest.raises(PageUnitError, match="requires total_pages"):
        parse_page_selector("6-total_pages")


def test_validate_page_unit_preserves_required_boundaries():
    result = validate_unit_text(page_unit(1, "机会成本模型", "assets/pages/p001.png"), expected_page=1, expected_image="assets/pages/p001.png")
    assert result["status"] == "passed"
    assert result["relation_status"] == "needs-review"
    assert result["checks"]["formula_standalone"] is True


def test_validate_text_only_page_unit_without_image():
    text = page_unit(1, "机会成本模型", "assets/pages/p001.png")
    text = text.replace("<!-- relation-status: needs-review -->", "<!-- relation-status: needs-review -->\n<!-- reader-image-action: omit -->")
    text = text.replace("\n## 原始页面图\n\n![原始页面图](assets/pages/p001.png)\n", "")

    result = validate_unit_text(text, expected_page=1)

    assert result["reader_image_action"] == "omit"
    assert result["image"] is None


def test_merge_sorts_units_without_rewriting_text(tmp_path: Path):
    p1 = tmp_path / "p001.md"
    p2 = tmp_path / "p002.md"
    p1.write_text(page_unit(1, "一", "assets/pages/p001.png"), encoding="utf-8")
    p2.write_text(page_unit(2, "二", "assets/pages/p002.png"), encoding="utf-8")
    output = tmp_path / "document-temp.md"
    result = merge_units([p2, p1], output)
    merged = output.read_text(encoding="utf-8")
    assert result["pages"] == [1, 2]
    assert merged.index("<!-- page-number: 1 -->") < merged.index("<!-- page-number: 2 -->")
    assert "assets/pages/p001.png" in merged
    assert "assets/pages/p002.png" in merged


def test_merge_preserves_confirmed_mermaid_and_png_fallback_verbatim(tmp_path: Path):
    unit = page_unit(1, "机会成本模型", "../assets/opportunity-cost-enhanced.png")
    unit = unit.replace("<!-- relation-status: needs-review -->", "<!-- relation-status: confirmed -->")
    mermaid = """## 结构化图示（Mermaid）

```mermaid
flowchart TD
    A[选择] --> B[机会成本]
```

![机会成本模型（PNG fallback）](../assets/opportunity-cost-enhanced.png)

机会成本模型

"""
    unit = unit.replace("## 原始页面图\n", mermaid + "## 原始页面图\n")
    source = tmp_path / "p001.md"
    output = tmp_path / "document-temp.md"
    source.write_text(unit, encoding="utf-8")

    merge_units([source], output)

    merged = output.read_text(encoding="utf-8")
    assert mermaid in merged
    assert "../assets/opportunity-cost-enhanced.png" in merged


def test_later_pages_require_a_passed_prior_gate(tmp_path: Path):
    source = tmp_path / "index.md"
    source.write_text("## 一\n\n正文\n\n![图](assets/pages/p001.png)\n\n## 二\n\n正文\n\n![图](assets/pages/p002.png)\n", encoding="utf-8")
    with pytest.raises(PageUnitError, match="prior gate"):
        split_pages(source, [2], tmp_path / "units", None, None)
    gate = tmp_path / "p001-validation.json"
    unit = tmp_path / "p001.md"
    unit.write_text(page_unit(1, "一", "assets/pages/p001.png"), encoding="utf-8")
    command = ["validate", "--unit", str(unit), "--report", str(gate)]
    assert main(command) == 1
    with pytest.raises(PageUnitError, match="human readability"):
        split_pages(source, [2], tmp_path / "units", None, gate)
    assert main([*command, "--manual-readability-passed"]) == 0
    paths = split_pages(source, [2], tmp_path / "units", None, gate)
    assert paths == [tmp_path / "units/p002.md"]


@pytest.mark.parametrize(("pages", "report", "message"), [
    ([1, 2], {}, "one repair stage"),
    ([5, 6], {}, "one repair stage"),
    ([2], {"scope": "single-page", "page": True}, "for page 1"),
    ([2], {"scope": "single-page", "page": 2}, "for page 1"),
    ([6], {"scope": "small-batch-2-5", "pages": [2, 3, 5]}, "all four pages"),
    ([6], {"scope": "small-batch-2-5", "pages": [2, 3, 4, 5.0]}, "all four pages"),
])
def test_later_split_rejects_wrong_or_cross_stage_coverage(tmp_path, pages, report, message):
    gate = tmp_path / "gate.json"
    gate.write_text(json.dumps({"status": "passed", "manual_readability": "passed", **report}), encoding="utf-8")
    with pytest.raises(PageUnitError, match=message):
        enforce_stage_gate(pages, gate)


def test_single_page_split_stops_before_later_page_body(tmp_path: Path):
    source = tmp_path / "index.md"
    source.write_bytes(
        "## 一\n\n正文\n\n![图](assets/pages/p001.png)\n\n## 二\n\n".encode("utf-8")
        + (b"later-page-body " * 100000)
        + b"\xff\xfe invalid later-page bytes"
    )
    output = tmp_path / "p001.md"
    split_pages(source, [1], None, output, None)
    assert "assets/pages/p001.png" in output.read_text(encoding="utf-8")


def test_hybrid_split_preserves_exact_first_page_without_ingesting_page_two(tmp_path: Path, capsys):
    source = tmp_path / "index.md"
    output = tmp_path / "p001.md"
    first_page = ("<!-- page:1 -->\r\n\r\n## 章一\r\n## 章二\r\n"
                  "![第 1 页](assets/page-001.png)\r\n\r\n").encode()
    source_bytes = b"# Book\r\n\r\n" + first_page + b"<!-- page:2 -->\r\n\xff\xfe"
    source.write_bytes(source_bytes)
    command = ["split", "--source-format", "hybrid-markers", "--source-document", str(source)]

    assert main([*command, "--output", str(output)]) == 0
    assert output.read_bytes() == first_page
    assert json.loads(capsys.readouterr().out)["review_status"] == "not-run"
    assert main([*command, "--output", str(source)]) == 2
    assert source.read_bytes() == source_bytes
    assert main([*command, "--pages", "2", "--output-dir", str(tmp_path)]) == 2
    assert not (tmp_path / "p002.md").exists()


def test_hybrid_split_rejects_duplicate_first_page_marker(tmp_path: Path):
    source, output = tmp_path / "index.md", tmp_path / "p001.md"
    source.write_bytes(b"<!-- page:1 -->\ntext\n<!-- page:1 -->\nother text\n")
    with pytest.raises(PageUnitError, match="expected hybrid page marker 2"):
        split_pages(source, [1], None, output, None, hybrid_markers=True)
    assert not output.exists()


def test_hybrid_first_page_guard_is_source_bound_and_does_not_unlock_later_pages(tmp_path, capsys):
    reader = tmp_path / "package" / "reader"
    reader.mkdir(parents=True)
    source = reader / "index.md"
    candidate = tmp_path / "candidate.md"
    report = tmp_path / "structure.json"
    baseline = "<!-- page:1 -->\n\n目录\n\n![原图](assets/page-001.png)\n"
    original = b"# Book\n\n" + baseline.encode() + b"<!-- page:2 -->\n\xff\xfe"
    source.write_bytes(original)
    candidate.write_text(baseline.replace("目录", "## 目录"), encoding="utf-8")
    command = ["validate-hybrid-first-page", "--source-document", str(source), "--candidate", str(candidate)]

    assert main([*command, "--report", str(report)]) == 0
    receipt = json.loads(report.read_text())
    assert receipt == json.loads(capsys.readouterr().out)
    assert receipt["manual_readability"] == "not-run"
    assert receipt["baseline_sha256"] != receipt["candidate_sha256"]
    with pytest.raises(PageUnitError, match="single-page gate"):
        enforce_stage_gate([2], report)
    assert main([*command, "--report", str(report)]) == 2
    assert main([*command, "--report", str(reader.parent / "validation.json")]) == 2
    assert source.read_bytes() == original


@pytest.mark.parametrize(("candidate_body", "code", "diagnostic"), [
    ("正文补字\n![原图](assets/page-001.png)\n", 1, "introduced reader content"),
    ("文\n![原图](assets/page-001.png)\n", 1, "omitted source text"),
    ("<!--\n正文\n-->\n![原图](assets/page-001.png)\n", 1, "non-heading Markdown syntax changed"),
    ("文正\n![原图](assets/page-001.png)\n", 1, "ordered source text"),
    ("正文\n![原图](assets/page-002.png)\n", 1, "original link lines changed"),
    ("正文\n![原图](assets/page-001.png)\n<!-- page:2 -->\n", 2, "exactly one literal hybrid page marker"),
])
def test_hybrid_first_page_guard_refuses_more_than_layout_changes(tmp_path, capsys, candidate_body, code, diagnostic):
    reader = tmp_path / "package" / "reader"
    reader.mkdir(parents=True)
    source, candidate, report = reader / "index.md", tmp_path / "candidate.md", tmp_path / "structure.json"
    source.write_text("<!-- page:1 -->\n正文\n![原图](assets/page-001.png)\n", encoding="utf-8")
    candidate.write_text("<!-- page:1 -->\n" + candidate_body, encoding="utf-8")
    assert main(["validate-hybrid-first-page", "--source-document", str(source), "--candidate", str(candidate),
                 "--report", str(report)]) == code
    captured = capsys.readouterr()
    assert diagnostic in captured.out + captured.err


@pytest.mark.parametrize("scenario", ["pass", "wrong-source", "changed-text", "wrong-raster", "no-visible-annotation"])
def test_annotation_image_receipt_preserves_page_and_requires_visible_source_pixels(tmp_path, monkeypatch, scenario):
    image_module = pytest.importorskip("PIL.Image")
    from adapters import page_markdown_units as units

    root, review = tmp_path / "package", tmp_path / "review"
    for parent in ("reader", "page-units", "evidence/page-routes"):
        (root / parent).mkdir(parents=True)
    (review / "assets").mkdir(parents=True)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"bound source")
    baseline = b"<!-- page:1 -->\n\nOriginal.\n"
    index = root / "reader/index.md"
    index.write_bytes(b"# Title\n\n" + baseline + b"<!-- page:2 -->\n\xff\xfe")
    unit = root / "page-units/p001.md"
    unit.write_bytes(baseline)
    route = root / "evidence/page-routes/p001.json"
    route.write_text(json.dumps({"page": 1, "route": "native-only", "status": "passed",
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "page_unit_sha256": hashlib.sha256(baseline).hexdigest()}))
    if scenario == "wrong-source":
        source.write_bytes(b"replacement source")
    candidate = review / "p001.md"
    body = baseline.replace(b"Original", b"Changed") if scenario == "changed-text" else baseline
    candidate.write_bytes(body + "\n![原 PDF 第 1 页（含批注）](assets/page-001.png)\n".encode())

    def png(color):
        stream = io.BytesIO()
        image_module.new("RGB", (4, 3), color).save(stream, format="PNG")
        return stream.getvalue()

    visible, hidden = png("red"), png("white")
    asset = review / "assets/page-001.png"
    asset.write_bytes(hidden if scenario == "wrong-raster" else visible)
    calls = []

    def render(args, **kwargs):
        assert args[:8] == ["pdftoppm", "-f", "1", "-l", "1", "-r", "220", "-png"]
        assert Path(args[-1]) == source
        calls.append("-hide-annotations" in args)
        return SimpleNamespace(stdout=hidden if calls[-1] and scenario != "no-visible-annotation" else visible, stderr=b"")

    monkeypatch.setattr(units.subprocess, "run", render)
    evidence = review / "evidence.json"
    before = {path: path.read_bytes() for path in (index, unit, route, candidate, asset, source)}
    code = main(["verify-hybrid-first-page-annotation-image", "--package", str(root), "--source", str(source),
                 "--candidate", str(candidate), "--report", str(evidence)])
    assert all(path.read_bytes() == data for path, data in before.items())
    assert calls == ([] if scenario in {"wrong-source", "changed-text"} else [False, True])
    if scenario == "pass":
        assert code == 0
        report = json.loads(evidence.read_text())
        assert report["visible_rgb_sha256"] != report["hidden_rgb_sha256"]
        assert report["manual_readability"] == "not-run"
        assert report["advances_repair_stage"] is False
        with pytest.raises(PageUnitError, match="single-page gate"):
            enforce_stage_gate([2], evidence)
    else:
        assert code == 2
        assert not evidence.exists()


def test_split_cli_can_infer_total_pages_for_dynamic_full_batch_selector(tmp_path: Path):
    source = tmp_path / "index.md"
    source.write_text(
        "## 一\n\n正文\n\n![图](assets/pages/p001.png)\n\n"
        "## 二\n\n正文\n\n![图](assets/pages/p002.png)\n\n"
        "## 三\n\n正文\n\n![图](assets/pages/p003.png)\n\n"
        "## 四\n\n正文\n\n![图](assets/pages/p004.png)\n\n"
        "## 五\n\n正文\n\n![图](assets/pages/p005.png)\n\n"
        "## 六\n\n正文\n\n![图](assets/pages/p006.png)\n",
        encoding="utf-8",
    )
    gate = tmp_path / "p002-p005-validation.json"
    command = ["validate-small-batch", "--report", str(gate)]
    for page in (5, 2, 4, 3):
        unit = tmp_path / f"p{page:03d}.md"
        unit.write_text(page_unit(page, "样本", f"assets/pages/p{page:03d}.png"), encoding="utf-8")
        command.extend(["--unit", str(unit)])
    assert main(command) == 1
    with pytest.raises(PageUnitError, match="human readability"):
        enforce_stage_gate([6], gate)
    assert main([*command, "--manual-readability-passed"]) == 0
    paths = split_pages(
        source,
        parse_page_selector("6-total_pages", total_pages=6),
        tmp_path / "units",
        None,
        gate,
    )
    assert paths == [tmp_path / "units/p006.md"]
