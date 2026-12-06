from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adapters.ebook_md_repair import image_references, preflight, run


class EbookMarkdownRepairTests(unittest.TestCase):
    def test_image_references_preserve_order_and_duplicates(self):
        source = "![a](a.png)\n![a](a.png)\n![b](assets/b.png)"
        self.assertEqual(image_references(source), [
            "![a](a.png)", "![a](a.png)", "![b](assets/b.png)"
        ])

    def test_preflight_ignores_heading_like_lines_inside_code(self):
        report = preflight("# Book\n\n```md\n## not a heading\n```\n\n## Chapter")
        self.assertEqual(report["h1_count"], 1)
        self.assertEqual(report["heading_count"], 2)
        self.assertFalse(report["unclosed_code_fence"])

    def test_repair_keeps_source_immutable_and_writes_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "book.md"
            output = root / "out" / "book.md"
            report = root / "report.json"
            original = "# Book\n\n![cover](cover.png)\n\n## Chapter\n\nBody text.\n"
            source.write_text(original, encoding="utf-8")

            def fake_formatter(*, run_root, source, destination, mode, config_path):
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(original, encoding="utf-8")
                return {"status": "passed", "model_applied": False, "method": "test-double"}

            with patch("adapters.ebook_md_repair.format_run_root", side_effect=fake_formatter):
                result = run(source, output, report, mode="deterministic", config=None)

            self.assertEqual(result["status"], "passed")
            self.assertEqual(source.read_text(encoding="utf-8"), original)
            self.assertEqual(output.read_text(encoding="utf-8"), original)
            self.assertTrue(report.is_file())


    def test_p0_markdown_fixture_preserves_reader_structures(self):
        fixture = Path(__file__).parent / "fixtures" / "ebook_md" / "basic.md"
        source = fixture.read_text(encoding="utf-8")
        report = preflight(source)
        self.assertEqual(report["h1_count"], 1)
        self.assertGreaterEqual(report["heading_count"], 2)
        self.assertFalse(report["unclosed_code_fence"])
        self.assertEqual(image_references(source), ["![Cover](assets/cover.png)"])
        self.assertIn("| Alpha | 1 |", source)
        self.assertIn('print("preserve code")', source)
        self.assertIn("$E = mc^2$", source)
        self.assertIn("https://example.com", source)

    def test_image_mutation_blocks_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "book.md"
            output = root / "out.md"
            report = root / "report.json"
            original = "# Book\n\n![cover](cover.png)\n\nBody text.\n"
            source.write_text(original, encoding="utf-8")

            def fake_formatter(*, run_root, source, destination, mode, config_path):
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text("# Book\n\nBody text.\n", encoding="utf-8")
                return {"status": "passed"}

            with patch("adapters.ebook_md_repair.format_run_root", side_effect=fake_formatter):
                result = run(source, output, report, mode="deterministic", config=None)

            self.assertEqual(result["status"], "needs-review")
            self.assertIn("image_reference_sequence_changed", result["blockers"])
            self.assertFalse(output.exists())
            self.assertTrue(source.exists())


if __name__ == "__main__":
    unittest.main()
