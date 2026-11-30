from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters import pdf_hybrid_cleanup_recovery as recovery


def _fixture():
    first = b"  Important qualifying clause\n"
    second = b"continues on this line.\n"
    previous = b"<!-- page:3 -->\n\nExisting body.\n"
    complete = b"<!-- page:3 -->\n\n" + first + second + b"Existing body.\n"
    receipt = {
        "contract": "page-markdown-noise-cleanup", "mode": "apply", "status": "passed", "selected_pages": [3],
        "files": [{"file": "p003.md", "page": 3, "changed": True, "input_sha256": recovery._digest(complete),
                   "output_sha256": recovery._digest(previous), "deletions": [
                       {"file": "p003.md", "line": i, "kind": "header-template", "rule_id": "auto-123456abcdef",
                        "raw": line.decode().rstrip("\n"), "line_sha256": recovery._digest(line)}
                       for i, line in enumerate((first, second), 3)]}],
    }
    return previous, complete, receipt, first + second


def test_restore_replays_live_text_on_the_same_page(monkeypatch, tmp_path):
    previous, complete, receipt, text = _fixture()
    calls = []
    def extract(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=text, stderr=b"")
    monkeypatch.setattr(recovery.subprocess, "run", extract)
    source = tmp_path / "input.pdf"

    recovery.verify_restored_unit(source, 3, previous, complete, receipt)

    assert calls == [["pdftotext", "-layout", "-f", "3", "-l", "3", str(source), "-"]]


@pytest.mark.parametrize("source_problem", ["different", "duplicate", "diagnostic"])
def test_restore_rejects_ambiguous_or_unverified_live_text(monkeypatch, source_problem):
    previous, complete, receipt, text = _fixture()
    layout, stderr = {
        "different": (b"The text was not on this page.\n", b""),
        "duplicate": (text + text, b""),
        "diagnostic": (text, b"PDF syntax error"),
    }[source_problem]
    monkeypatch.setattr(recovery.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=layout, stderr=stderr))

    with pytest.raises(ValueError, match="unique ordered match"):
        recovery.verify_restored_unit(Path("source.pdf"), 3, previous, complete, receipt)


def test_restore_rejects_additional_changes_even_with_a_matching_full_digest():
    previous, complete, receipt, _ = _fixture()
    complete = complete.replace(b"Existing body.", b"Rewritten body.")
    receipt["files"][0]["input_sha256"] = recovery._digest(complete)

    with pytest.raises(ValueError, match="other than the recorded deletions"):
        recovery.verify_restored_unit(Path("source.pdf"), 3, previous, complete, receipt)
