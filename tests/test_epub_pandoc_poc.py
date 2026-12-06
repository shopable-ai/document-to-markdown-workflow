from __future__ import annotations

import base64
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from adapters.epub_pandoc_poc import convert_epub_with_pandoc, sha256_file


PANDOC = shutil.which("pandoc")
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/k2kAAAAASUVORK5CYII="
)


def write_complex_epub(path: Path) -> None:
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0" unique-identifier="book-id">
  <metadata><dc:identifier id="book-id">urn:uuid:ebook-md-poc</dc:identifier><dc:title>Fixture Book</dc:title><dc:language>en</dc:language></metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>
    <item id="cover" href="images/cover.png" media-type="image/png"/>
  </manifest>
  <spine><itemref idref="chapter"/></spine>
</package>"""
    nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
  <head><title>Contents</title></head><body><nav epub:type="toc"><ol><li><a href="chapter.xhtml">Chapter One</a></li></ol></nav></body>
</html>"""
    chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Chapter One</title></head><body>
<h1>Chapter One</h1>
<p>Intro paragraph with <a href="https://example.com">an external link</a>.</p>
<ul><li>Alpha item</li><li>Beta item</li></ul>
<ol><li>Step one</li><li>Step two</li></ol>
<table><thead><tr><th>Key</th><th>Value</th></tr></thead><tbody><tr><td>A</td><td>1</td></tr></tbody></table>
<pre><code class="language-python">print("hi")</code></pre>
<p>Formula <math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi><mo>=</mo><msup><mi>y</mi><mn>2</mn></msup></math></p>
<p><img src="images/cover.png" alt="cover"/></p>
</body></html>"""
    with zipfile.ZipFile(path, "w") as epub:
        epub.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        epub.writestr("META-INF/container.xml", container)
        epub.writestr("OEBPS/content.opf", opf)
        epub.writestr("OEBPS/nav.xhtml", nav)
        epub.writestr("OEBPS/chapter.xhtml", chapter)
        epub.writestr("OEBPS/images/cover.png", PNG_1X1)


@unittest.skipUnless(PANDOC, "Pandoc is required for the EPUB conversion POC")
class PandocEpubConversionPocTests(unittest.TestCase):
    def test_real_pandoc_conversion_preserves_core_epub_structures_and_image_asset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "fixture.epub"
            staging = root / "staging"
            write_complex_epub(source)
            source_hash_before = sha256_file(source)

            result = convert_epub_with_pandoc(source, staging)

            markdown = result["markdown_path"].read_text(encoding="utf-8")
            report = result["conversion_report"]
            self.assertIn("Chapter One", markdown)
            self.assertIn("Alpha item", markdown)
            self.assertIn("Beta item", markdown)
            self.assertIn("Step one", markdown)
            self.assertIn("Step two", markdown)
            lines = markdown.splitlines()
            self.assertTrue(any(line.lstrip().startswith(("-", "*", "+")) and "Alpha item" in line for line in lines))
            self.assertTrue(any(line.lstrip().startswith(("-", "*", "+")) and "Beta item" in line for line in lines))
            self.assertTrue(any(line.lstrip().startswith(("1.", "1)")) and "Step one" in line for line in lines))
            self.assertTrue(any(line.lstrip().startswith(("2.", "2)")) and "Step two" in line for line in lines))
            table_preserved = (
                any(line.lstrip().startswith("|") and "Key" in line and "Value" in line for line in lines)
                and any(line.lstrip().startswith("|") and "A" in line and "1" in line for line in lines)
            ) or ("<th>Key" in markdown and "<td>A" in markdown)
            self.assertTrue(table_preserved)
            self.assertIn("https://example.com", markdown)
            code_block_preserved = any(
                line.strip().startswith(("\x60\x60\x60", "~~~"))
                and index + 1 < len(lines)
                and "print" in lines[index + 1]
                for index, line in enumerate(lines)
            )
            self.assertTrue(code_block_preserved)
            self.assertIn("x", markdown)
            self.assertIn("y", markdown)
            self.assertTrue(any(line.lstrip().startswith("![") and "assets/" in line for line in lines))
            self.assertGreaterEqual(report["assetCount"], 1)
            self.assertTrue(report["assetInventory"])
            for asset in report["assetInventory"]:
                self.assertTrue((staging / asset["path"]).is_file())
            self.assertEqual(source_hash_before, sha256_file(source))
            self.assertEqual(report["status"], "converted-needs-validation")
            self.assertEqual(report["sourceMapStatus"], "not-provided-by-this-poc")
            self.assertTrue((staging / "conversion-report.json").is_file())

    def test_rejects_non_epub_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "book.txt"
            source.write_text("not an EPUB", encoding="utf-8")
            with self.assertRaisesRegex(Exception, "extension must be .epub"):
                convert_epub_with_pandoc(source, root / "staging")


if __name__ == "__main__":
    unittest.main()
