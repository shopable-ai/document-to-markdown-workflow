import hashlib

import pytest

from preview import book_export, book_format, server


@pytest.mark.skipif(book_format.executor() is None, reason="expects a local Pandoc executable")
def test_formatting_batch_keeps_readers_and_rejects_content_loss(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    root = app.state_dir / "formatted"
    root.mkdir()
    original = b"# Book\n\nA line about the river.\nAnother line about the river.\n\n![Map](images/map.png)\n\n![Map](images/map.png)\n"
    hard_break = b"# Book\n\nEast of the river.  \nWest of the river.\n"
    picture = tmp_path / "map.png"
    picture.write_bytes(b"fixture image bytes")

    def reader(task_id, source, assets):
        index = tmp_path / (task_id + ".md")
        if source is not None:
            index.write_bytes(source)
        digest = hashlib.sha256(source or b"").hexdigest()
        return book_export.Reader(task_id, "Book.pdf", index, digest, assets)

    good = reader("a" * 32, original, {"images/map.png": picture})
    review = reader("b" * 32, hard_break, {})
    missing = reader("c" * 32, None, {})
    records = {item.id: item for item in (good, review, missing)}
    monkeypatch.setattr(app, "export_readers", lambda ids: [records[task_id] for task_id in ids])

    app.format_books([good, missing, review], root, book_format.executor())

    state = server.Preview(app.state_dir, app.output_root).data["formatting"]
    assert [state[item.id]["status"] for item in (good, missing, review)] == ["completed", "failed", "needs-review"]
    assert "run" not in state[missing.id]
    result = root / state[good.id]["run"]
    draft = (result / "reader/index.md").read_bytes()
    assert draft != original
    assert draft.count(b"![Map](images/map.png)") == 2
    assert (result / "reader/images/map.png").read_bytes() == picture.read_bytes()
    assert good.markdown.read_bytes() == original
    assert review.markdown.read_bytes() == hard_break
    report = server.read_record(root / state[review.id]["run"], "format-validation.json")
    assert report["blockers"] == ["markdown_structure_or_content_changed"]
