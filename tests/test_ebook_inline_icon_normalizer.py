import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from adapters.ebook_inline_icon_normalizer import (
    apply_markdown_inline_icons,
    scan_markdown_inline_icons,
)


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "adapters" / "ebook_inline_icon_normalizer.py"
NATIVE_EPUB_SCRIPT = ROOT / "skills" / "native-epub-to-markdown" / "scripts" / "epub_to_markdown.py"


def _make_image(path: Path, size: tuple[int, int], color: tuple[int, int, int] = (0, 0, 0), fmt: str = "PNG") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color=color)
    img.save(path, format=fmt)


def test_five_gate_classification_and_false_positive_protection(tmp_path: Path):
    assets = tmp_path / "assets"
    _make_image(assets / "sq.jpg", (8, 8), fmt="JPEG")
    _make_image(assets / "check.png", (15, 11))
    _make_image(assets / "tip.png", (60, 78))
    _make_image(assets / "warning.png", (16, 16))  # Tiny, but semantic exclusion must block Tier A!
    _make_image(assets / "tick.jpg", (20, 18), fmt="JPEG")  # Low-freq tiny leading icon -> Tier B
    _make_image(assets / "Equation7-9.jpg", (11, 32), fmt="JPEG")  # Inline equation -> Tier C
    _make_image(assets / "arrow.png", (14, 14))  # Tiny mid-sentence operator -> Tier C
    _make_image(assets / "scattered.png", (10, 10))  # Tiny high-freq leading, but ZERO clustering -> Tier B
    _make_image(assets / "banner.png", (400, 120))  # Repeated standalone banner -> Tier B
    _make_image(assets / "fig1.png", (800, 600))  # Normal figure -> Tier C

    md = tmp_path / "index.md"
    md.write_text(
        "\n".join([
            "# Test Book",
            "",
            "List A:",
            "",
            "![Images](assets/sq.jpg) **First**: Alpha",
            "",
            "![Images](assets/sq.jpg) **Second**: Beta",
            "",
            "![Images](assets/sq.jpg) **Third**: Gamma",
            "",
            "![Images](assets/sq.jpg) **Fourth**: Delta",
            "",
            "![Images](assets/sq.jpg) **Fifth**: Epsilon",
            "",
            "List B:",
            "![Bullet](assets/check.png) Item 1",
            "![Bullet](assets/check.png) Item 2",
            "![Bullet](assets/check.png) Item 3",
            "",
            "![Tip](assets/tip.png) Useful tip one.",
            "Normal paragraph between tips.",
            "![Tip](assets/tip.png) Useful tip two.",
            "Another paragraph.",
            "![Tip](assets/tip.png) Useful tip three.",
            "",
            "![Warning](assets/warning.png) Warn 1",
            "![Warning](assets/warning.png) Warn 2",
            "![Warning](assets/warning.png) Warn 3",
            "![Warning](assets/warning.png) Warn 4",
            "![Warning](assets/warning.png) Warn 5",
            "",
            "![img](assets/tick.jpg) **Single leading tick**",
            "",
            "Consider matrix ![img](assets/Equation7-9.jpg) with direction prompt ![img](assets/arrow.png) image.",
            "",
            "![img](assets/scattered.png) Scattered 1",
            "Prose 1",
            "![img](assets/scattered.png) Scattered 2",
            "Prose 2",
            "![img](assets/scattered.png) Scattered 3",
            "Prose 3",
            "![img](assets/scattered.png) Scattered 4",
            "Prose 4",
            "![img](assets/scattered.png) Scattered 5",
            "",
            "![Banner](assets/banner.png)",
            "![Banner](assets/banner.png)",
            "![Banner](assets/banner.png)",
            "![Banner](assets/banner.png)",
            "![Banner](assets/banner.png)",
            "",
            "![Figure 1](assets/fig1.png)",
            "",
            "```markdown",
            "![Images](assets/sq.jpg) Literal example inside code fence must never be altered",
            "```",
            "",
        ]),
        encoding="utf-8",
    )

    report = scan_markdown_inline_icons(md)
    by_asset = {item["asset"]: item for item in report["assets"]}

    assert by_asset["assets/sq.jpg"]["decision"] == "auto-bullet-list"
    assert by_asset["assets/sq.jpg"]["total_occurrences"] == 5
    assert by_asset["assets/check.png"]["decision"] == "auto-bullet-list"
    assert by_asset["assets/check.png"]["total_occurrences"] == 3

    # Tier B review candidates (NEVER auto-deleted)
    assert by_asset["assets/tip.png"]["decision"] == "review-candidate"
    assert by_asset["assets/warning.png"]["decision"] == "review-candidate"
    assert "filename_token:warning" in by_asset["assets/warning.png"]["semantic_exclusions"]
    assert by_asset["assets/tick.jpg"]["decision"] == "review-candidate"
    assert by_asset["assets/tick.jpg"]["reason_code"] == "low-frequency-tiny-leading-icon-candidate"
    assert by_asset["assets/scattered.png"]["decision"] == "review-candidate"
    assert by_asset["assets/scattered.png"]["gates"]["list_clustering"] is False
    assert by_asset["assets/banner.png"]["decision"] == "review-candidate"
    assert by_asset["assets/banner.png"]["reason_code"] == "repeated-standalone-decorative-image-candidate"

    # Tier C preserved untouched
    assert by_asset["assets/Equation7-9.jpg"]["decision"] == "preserve"
    assert by_asset["assets/arrow.png"]["decision"] == "preserve"
    assert by_asset["assets/fig1.png"]["decision"] == "preserve"


def test_apply_preview_hash_lock_write_quarantine_and_cross_md_safety(tmp_path: Path):
    book = tmp_path / "book"
    assets = book / "assets"
    _make_image(assets / "sq.jpg", (8, 8), fmt="JPEG")
    _make_image(assets / "shared.jpg", (8, 8), fmt="JPEG")
    _make_image(assets / "tip.png", (60, 78))

    md = book / "index.md"
    md.write_text(
        "\n".join([
            "# Book",
            "",
            "![Images](assets/sq.jpg) **One**",
            "",
            "![Images](assets/sq.jpg) **Two**",
            "",
            "![Images](assets/sq.jpg) **Three**",
            "",
            "![Images](assets/shared.jpg) Shared A",
            "![Images](assets/shared.jpg) Shared B",
            "![Images](assets/shared.jpg) Shared C",
            "",
            "![Tip](assets/tip.png) Remember this.",
            "Between tips.",
            "![Tip](assets/tip.png) Second tip.",
            "Between tips 2.",
            "![Tip](assets/tip.png) Third tip.",
            "",
            "```md",
            "![Images](assets/sq.jpg) Code fence stays literal",
            "```",
            "",
        ]),
        encoding="utf-8",
    )
    # Sibling markdown still references assets/shared.jpg -> quarantine MUST retain it!
    (book / "appendix.md").write_text("![Images](assets/shared.jpg) Appendix item\n", encoding="utf-8")

    scan_report_path = tmp_path / "scan.json"
    scan_proc = subprocess.run(
        [sys.executable, str(CLI), "scan", str(md), "--report", str(scan_report_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    scan_data = json.loads(scan_proc.stdout)
    assert scan_data["auto_bullet_count"] == 2

    # Preview mode does not modify disk.
    original_bytes = md.read_bytes()
    preview = apply_markdown_inline_icons(md, report_path=scan_report_path, write=False)
    assert preview["written"] is False
    assert preview["converted_occurrence_count"] == 6
    assert md.read_bytes() == original_bytes

    # Apply with write + quarantine + explicit Tier B callout approval.
    backup_dir = tmp_path / "backup-run-1"
    applied = apply_markdown_inline_icons(
        md,
        report_path=scan_report_path,
        approved_assets=[{"asset": "assets/tip.png", "action": "callout", "label": "Tip"}],
        write=True,
        quarantine_assets=True,
        backup_dir=backup_dir,
    )
    assert applied["written"] is True
    assert applied["converted_by_asset"] == {"assets/sq.jpg": 3, "assets/shared.jpg": 3, "assets/tip.png": 3}

    updated = md.read_text(encoding="utf-8")
    assert "- **One**\n- **Two**\n- **Three**" in updated
    assert "> **Tip:** Remember this." in updated
    assert "![Images](assets/sq.jpg) Code fence stays literal" in updated

    # sq.jpg and tip.png have 0 references across all .md files -> quarantined to backup.
    assert not (assets / "sq.jpg").exists()
    assert not (assets / "tip.png").exists()
    assert (backup_dir / "assets" / "sq.jpg").is_file()
    assert (backup_dir / "assets" / "tip.png").is_file()
    assert (backup_dir / "index.md").read_bytes() == original_bytes

    # shared.jpg is still referenced by appendix.md -> MUST remain in assets/!
    assert (assets / "shared.jpg").is_file()
    assert any(item["asset"] == "assets/shared.jpg" and item["reason"] == "still-referenced" for item in applied["retained_assets"])

    # Stale scan report hash-lock MUST fail closed.
    with pytest.raises(RuntimeError, match="markdown_sha256 drift"):
        apply_markdown_inline_icons(md, report_path=scan_report_path, write=False)


def test_native_epub_fallback_normalizes_bullet_icons(tmp_path: Path):
    sq_path = tmp_path / "sq.jpg"
    fig_path = tmp_path / "diagram.png"
    _make_image(sq_path, (8, 8), fmt="JPEG")
    _make_image(fig_path, (320, 200))

    epub = tmp_path / "bullets.epub"
    with zipfile.ZipFile(epub, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OPS/package.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr(
            "OPS/package.opf",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="b">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Bullet EPUB</dc:title></metadata>'
            '<manifest>'
            '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="sq" href="images/sq.jpg" media-type="image/jpeg"/>'
            '<item id="fig" href="images/diagram.png" media-type="image/png"/>'
            '</manifest>'
            '<spine><itemref idref="ch1"/></spine></package>',
        )
        archive.writestr(
            "OPS/ch1.xhtml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
            '<h1>Chapter 1</h1>'
            '<p>Key points:</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images"/> Point one</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images"/> Point two</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images"/> Point three</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images"/> Point four</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images"/> Point five</p>'
            '<p><img src="images/diagram.png" alt="Architecture"/></p>'
            '</body></html>',
        )
        archive.write(sq_path, "OPS/images/sq.jpg")
        archive.write(fig_path, "OPS/images/diagram.png")

    out_root = tmp_path / "out"
    proc = subprocess.run(
        [sys.executable, str(NATIVE_EPUB_SCRIPT), "--source", str(epub), "--output-root", str(out_root)],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["status"] == "passed"
    assert payload["asset_count"] == 1

    index_md = (out_root / "index.md").read_text(encoding="utf-8")
    assert "- Point one\n- Point two\n- Point three\n- Point four\n- Point five" in index_md
    assert "sq.jpg" not in index_md
    assert "![diagram](assets/diagram.png)" in index_md
    assert not (out_root / "assets" / "sq.jpg").exists()
    assert (out_root / "assets" / "diagram.png").is_file()

    evidence = json.loads((out_root / "evidence" / "inline-icon-normalization.json").read_text(encoding="utf-8"))
    assert evidence["normalized_asset_count"] == 1
    assert evidence["converted_occurrence_count"] == 5
