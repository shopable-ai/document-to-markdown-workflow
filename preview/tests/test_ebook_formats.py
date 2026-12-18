import base64
import hashlib
import io
import json
import re
import struct
import subprocess
import time
import zipfile
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from preview import ebook_converter, server
from preview.tests.test_server import running

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)
JPG_1X1 = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def make_epub(path: Path, *, title: str = "测试电子书", encrypted: bool = False) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        if encrypted:
            archive.writestr(
                "META-INF/encryption.xml",
                '<?xml version="1.0"?>'
                '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"'
                ' xmlns:enc="http://www.w3.org/2001/04/xmlenc#">'
                '<enc:EncryptedData>'
                '<enc:EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>'
                '<enc:CipherData><enc:CipherReference URI="OEBPS/ch1.xhtml"/></enc:CipherData>'
                "</enc:EncryptedData></encryption>",
            )
        archive.writestr(
            "OEBPS/content.opf",
            f'<?xml version="1.0" encoding="utf-8"?>'
            f'<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="u">'
            f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title></metadata>'
            f"<manifest>"
            f'<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>'
            f'<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            f'<item id="img1" href="images/cover.jpg" media-type="image/jpeg"/>'
            f'<item id="img2" href="images/fig.png" media-type="image/png"/>'
            f"</manifest>"
            f'<spine><itemref idref="cover"/><itemref idref="ch1"/></spine>'
            f"</package>",
        )
        archive.writestr(
            "OEBPS/cover.xhtml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:xlink="http://www.w3.org/1999/xlink">'
            '<body><svg viewBox="0 0 10 10"><image xlink:href="images/cover.jpg"/></svg></body></html>',
        )
        archive.writestr(
            "OEBPS/ch1.xhtml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml">'
            '<body><h1>第一章 开始</h1><p>EPUB 正文内容。</p>'
            '<figure><img src="images/fig.png" alt="插图一"/><figcaption>图注说明</figcaption></figure>'
            "</body></html>",
        )
        archive.writestr("OEBPS/images/cover.jpg", JPG_1X1)
        archive.writestr("OEBPS/images/fig.png", PNG_1X1)


def make_palmdoc_mobi(path: Path, html: str, img: bytes | None = None, title: str = "测试MOBI") -> None:
    text_bytes = html.encode("utf-8")
    records: list[bytes | None] = [None, text_bytes]
    first_img = 0xFFFFFFFF
    if img is not None:
        first_img = 2
        records.append(img)
    title_bytes = title.encode("utf-8")
    rec0 = bytearray(244 + len(title_bytes))
    struct.pack_into(">HHIHHHH", rec0, 0, 1, 0, len(text_bytes), 1, 4096, 0, 0)
    rec0[16:20] = b"MOBI"
    struct.pack_into(">I", rec0, 20, 228)
    struct.pack_into(">I", rec0, 28, 65001)
    struct.pack_into(">II", rec0, 84, 244, len(title_bytes))
    struct.pack_into(">I", rec0, 108, first_img)
    rec0[244:] = title_bytes
    records[0] = bytes(rec0)
    header = bytearray(78 + len(records) * 8)
    header[60:68] = b"BOOKMOBI"
    struct.pack_into(">H", header, 76, len(records))
    offset = len(header)
    for idx, rec in enumerate(records):
        assert rec is not None
        struct.pack_into(">II", header, 78 + idx * 8, offset, idx)
        offset += len(rec)
    path.write_bytes(bytes(header) + b"".join(records))  # type: ignore[arg-type]


def test_detect_and_decode_text_cjk_tie_breaker():
    zh_text = "第一章 开端\n这里是中文测试内容。\n"
    decoded, enc = ebook_converter.detect_and_decode_text(zh_text.encode("gb18030"))
    assert enc == "gb18030"
    assert decoded == zh_text

    ko_text = "제1장 시작\n여기는 한국어 테스트 내용입니다.\n"
    decoded_ko, enc_ko = ebook_converter.detect_and_decode_text(ko_text.encode("cp949"))
    assert enc_ko == "cp949"
    assert decoded_ko == ko_text

    with pytest.raises(ValueError):
        ebook_converter.detect_and_decode_text(b"\x00\x01\x02\x03")


def test_import_rejects_drm_and_unsupported_formats(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    drm_epub = tmp_path / "drm.epub"
    make_epub(drm_epub, encrypted=True)
    raw = drm_epub.read_bytes()
    with pytest.raises(server.APIError) as exc_info:
        app.import_file("drm.epub", io.BytesIO(raw), len(raw))
    assert exc_info.value.status == 400
    assert exc_info.value.payload["error"]["code"] == "drm_protected"

    with running(server.Server(0, app)) as port:
        req = Request(
            f"http://127.0.0.1:{port}{server.API}import",
            data=b"hello",
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": "bad.xyz",
            },
        )
        with pytest.raises(HTTPError) as http_err:
            urlopen(req, timeout=5)
        assert http_err.value.code == 400


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
def test_multiformat_http_import_convert_preview_export_and_delete(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    export_root = tmp_path / "exports"
    monkeypatch.setattr(server.book_export, "DEFAULT_DIRECTORY", export_root)

    epub = tmp_path / "novel.epub"
    make_epub(epub)
    mobi = tmp_path / "pocket.mobi"
    make_palmdoc_mobi(mobi, '<html><body><h1>MOBI标题</h1><p>正文内容</p><img recindex="00001"/></body></html>', PNG_1X1)
    txt = tmp_path / "notes.txt"
    txt.write_bytes("第一章 开端\n这里是纯文本。\n".encode("gb18030"))
    fb2 = tmp_path / "story.fb2"
    fb2.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<FictionBook xmlns="http://www.gflib.org">'
        "<description><title-info><book-title>FB2 样书</book-title></title-info></description>"
        "<body><section><title><p>第一节</p></title><p>FB2 正文。</p></section></body></FictionBook>",
        encoding="utf-8",
    )
    src_md = tmp_path / "src.md"
    src_md.write_text("# DOCX 标题\n\nWord 正文。\n", encoding="utf-8")
    docx = tmp_path / "doc.docx"
    subprocess.run(["pandoc", str(src_md), "-o", str(docx)], check=True)

    samples = [epub, mobi, txt, fb2, docx]
    with running(server.Server(0, app)) as port:
        base = f"http://127.0.0.1:{port}{server.API}"
        imported_ids = []
        for sample in samples:
            data = sample.read_bytes()
            req = Request(
                base + "import",
                data=data,
                headers={
                    "Content-Type": "application/octet-stream",
                    "X-File-Name": sample.name,
                },
            )
            with urlopen(req, timeout=10) as resp:
                payload = json.load(resp)
            assert payload["duplicate"] is False
            imported_ids.append(payload["file"]["id"])

        start_req = Request(
            base + "start",
            data=json.dumps({"ids": imported_ids, "book_jobs": 2}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(start_req, timeout=10) as resp:
            snapshot = json.load(resp)

        assert ".epub" in snapshot["capabilities"]["extensions"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with urlopen(base + "state", timeout=5) as resp:
                snapshot = json.load(resp)
            batch = snapshot["batches"][0]
            if batch["status"] not in server.ACTIVE:
                break
            time.sleep(0.1)

        assert batch["status"] == "completed"
        tasks_by_name = {t["name"]: t for t in batch["tasks"]}
        assert tasks_by_name["novel.epub"]["format"] == "epub"
        assert tasks_by_name["novel.epub"]["unit_label"] == "章"
        assert tasks_by_name["novel.epub"]["asset_count"] == 2
        assert tasks_by_name["pocket.mobi"]["asset_count"] == 1
        assert all(t["status"] == "passed" and t["markdown"] and t["report"] for t in batch["tasks"])

        epub_id = tasks_by_name["novel.epub"]["id"]
        with urlopen(base + f"task/{epub_id}/markdown", timeout=5) as resp:
            md_text = resp.read().decode("utf-8")
        assert "EPUB 正文内容。" in md_text
        assert "图注说明" in md_text

        with urlopen(base + f"task/{epub_id}/zip", timeout=5) as resp:
            with zipfile.ZipFile(io.BytesIO(resp.read())) as zf:
                assert zf.testzip() is None
                assert "index.md" in zf.namelist()
                assert server.REPORT in zf.namelist()
                assert sum(name.startswith("assets/") for name in zf.namelist()) == 2

        export_req = Request(
            base + "export",
            data=json.dumps({"ids": [epub_id, tasks_by_name["notes.txt"]["id"]], "mode": "folder"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(export_req, timeout=10) as resp:
            receipt = json.load(resp)
        assert receipt["count"] == 2
        exported_dir = Path(receipt["path"])
        assert (exported_dir / "novel" / "index.md").is_file()
        assert (exported_dir / "notes.md").is_file()

        del_req = Request(
            base + "delete-book",
            data=json.dumps({"id": epub_id}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(del_req, timeout=10) as resp:
            del_state = json.load(resp)
        assert all(t["id"] != epub_id for t in del_state["batches"][0]["tasks"])
        with pytest.raises(HTTPError) as gone:
            urlopen(base + f"task/{epub_id}/markdown", timeout=5)
        assert gone.value.code == 404


def test_mixed_pdf_and_ebook_batch_routes_correctly(tmp_path, monkeypatch):
    def fake_pdf_facts(path: Path):
        data = path.read_bytes()
        if not data.startswith(b"%PDF-"):
            raise server.APIError(400, "invalid_pdf", "bad pdf")
        return hashlib.sha256(data).hexdigest(), 3, server.file_identity(path)

    monkeypatch.setattr(server, "source_facts", fake_pdf_facts)
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    app.save_storage_settings({"auto_reclaim_sources": False})
    commands = []
    monkeypatch.setattr(app, "command", lambda action, *args: commands.append((action, args)) or {"status": "queued"})

    pdf_bytes = b"%PDF-1.4\nmixed\n%%EOF\n"
    txt_bytes = "混合测试文本。\n".encode("utf-8")
    pdf_file = app.import_file("part1.pdf", io.BytesIO(pdf_bytes), len(pdf_bytes))["file"]
    txt_file = app.import_file("part2.txt", io.BytesIO(txt_bytes), len(txt_bytes))["file"]

    app.start({"ids": [pdf_file["id"], txt_file["id"]], "book_jobs": 1})
    batch = app.data["batches"][0]
    assert commands and commands[0][0] == "start"
    listed = app.source_list(batch).read_text(encoding="utf-8").splitlines()
    assert listed == [str(app.source(pdf_file))]

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if batch["id"] not in app.active_ebook_batches:
            break
        time.sleep(0.05)

    eb_records = app.read_ebook_state(batch)
    assert eb_records[txt_file["id"]]["status"] == "passed"

    # The PDF manager has not registered. Retrying dispatch must not restart the ebook worker a second time.
    launches = []
    launch_ebooks = app._launch_ebooks

    def record_launch(batch, *, resume=False):
        launches.append(resume)
        launch_ebooks(batch, resume=resume)

    monkeypatch.setattr(app, "_launch_ebooks", record_launch)
    app.control("resume", {"id": batch["id"], "confirmed_ids": [pdf_file["id"], txt_file["id"]]})
    assert launches == [True] and [command[0] for command in commands] == ["start", "start"]
    assert app.read_ebook_state(batch) == eb_records


def test_explicit_batch_resume_skips_superseded_ebook_and_retries_other_failure(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    for i in range(2):
        data = f"text {i}".encode()
        app.import_file(f"{i}.txt", io.BytesIO(data), len(data))
    books = app.data["pending"]
    ids = [book["id"] for book in books]
    original = app.new_batch(books, 1)
    app.save(pending=[], batches=[original])
    old = {"status": "failed", "reason": "previous failure"}
    app.write_ebook_state(original, {key: old for key in ids})
    app.retry_book({"id": ids[0]})
    deadline = time.monotonic() + 10
    while app.active_ebook_batches:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert app.state()["batches"][1]["tasks"][0]["status"] == "passed"
    assert app.read_ebook_state(original) == {key: old for key in ids}
    app.control("resume", {"id": original["id"], "confirmed_ids": ids})
    while app.active_ebook_batches:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    records = app.read_ebook_state(original)
    assert records[ids[0]] == old
    assert records[ids[1]]["status"] == "passed"


@pytest.mark.parametrize("digest_matches", [True, False], ids=["matching-sha256", "mismatched-sha256"])
def test_uploaded_markdown_device_change_after_restart(tmp_path, digest_matches):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    app.save_storage_settings({"auto_reclaim_sources": False})
    ids = []
    for name, data in (("book.md", b"# Original\n"), ("keep.md", b"# Keep\n")):
        ids.append(app.import_file(name, io.BytesIO(data), len(data))["file"]["id"])
    batch = app.start({"ids": ids})["batches"][0]
    deadline = time.monotonic() + 10
    while batch["status"] in server.ACTIVE and time.monotonic() < deadline:
        time.sleep(0.05)
        batch = app.state()["batches"][0]
    assert batch["status"] == "completed"
    assert [task["status"] for task in batch["tasks"]] == ["passed", "passed"]

    record = app.data["batches"][0]
    book, sibling = record["files"]
    source = app.source(book)
    package = app.ebook_package_dir(record, book)
    retained = (app.source(sibling), app.ebook_package_dir(record, sibling) / server.INDEX)
    before = {path: path.read_bytes() for path in retained}
    if not digest_matches:
        # Keep the original digest and report, but match all current stat fields except st_dev.
        source.write_bytes(b"# Modified\n")
        book["identity"] = list(server.file_identity(source))
    assert len(book["identity"]) == 5
    book["identity"][0] += 1
    app.save()

    restarted = server.Preview(app.state_dir, app.output_root)
    with running(server.Server(0, restarted, janitor_interval=0)) as port:
        base = f"http://127.0.0.1:{port}{server.API}"

        def post(endpoint, body):
            request = Request(base + endpoint, data=json.dumps(body).encode(),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=5) as resp:
                return json.load(resp)

        with urlopen(base + "state", timeout=5) as resp:
            tasks = json.load(resp)["batches"][0]["tasks"]
        assert [task["id"] for task in tasks] == ids
        task = tasks[0]
        if digest_matches:
            assert task["status"] == "passed" and task["markdown"] and task["can_delete"]
            result = post("delete-book", {"id": book["id"]})
            assert result["cleanup_pending"] is False
            assert not source.exists() and not package.exists()
            expected_ids = [sibling["id"]]
        else:
            assert task["status"] == "needs-review"
            result = post("delete-books", {"ids": [book["id"]]})
            assert result["deleted_count"] == result["pending_count"] == 0
            failure, = result["failed"]
            assert failure["id"] == book["id"] and "导入副本" in failure["message"]
            assert source.read_bytes() == b"# Modified\n"
            assert (package / server.INDEX).is_file()
            expected_ids = ids

        with urlopen(base + "state", timeout=5) as resp:
            refreshed = json.load(resp)

    for state in (result, refreshed, server.Preview(app.state_dir, app.output_root).state()):
        tasks = state["batches"][0]["tasks"]
        assert [task["id"] for task in tasks] == expected_ids
        assert tasks[-1]["status"] == "passed" and tasks[-1]["markdown"]
    assert {path: path.read_bytes() for path in retained} == before


def test_five_book_recovery_survives_restart_and_continues_after_failure(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    app.concurrency_policy.update(max=2)
    for index in range(5):
        content = f"# Sample {index}\n\nTest book.\n".encode()
        app.import_file(f"{index}.md", io.BytesIO(content), len(content))
    books = app.data["pending"]
    ids = [book["id"] for book in books]
    original = app.new_batch(books, 2)
    app.save(pending=[], batches=[original])
    app.write_ebook_state(original, {key: {"status": "failed"} for key in ids})
    payload = {"ids": ids, "request_id": "a" * 32, "book_jobs": 2}
    with running(server.Server(0, app)) as port:
        with app.lock:
            app.active_ebook_batches.add(original["id"])
        request = Request(f"http://127.0.0.1:{port}{server.API}recover-books", json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=5) as response:
            tasks = json.load(response)["batches"][0]["tasks"]
        assert len(tasks) == 5 and all(task["recovery"]["phase"] == "waiting" for task in tasks)
        assert not app.retries()

    reopened = server.Preview(app.state_dir, app.output_root)
    reopened.concurrency_policy.update(max=2)
    assert len(reopened.pending_recoveries()) == 5
    reopened.source(books[0]).write_bytes(b"changed after submission")
    convert = ebook_converter.convert_ebook_to_package
    barrier = Barrier(2, timeout=5)

    def checked_conversion(source, package, **kwargs):
        barrier.wait()  # Each pair must actually overlap in the converter.
        if source.name == "2.md":
            raise ValueError("fixture conversion failed")
        return convert(source, package, **kwargs)

    monkeypatch.setattr(ebook_converter, "convert_ebook_to_package", checked_conversion)
    with running(server.Server(0, reopened)):
        deadline = time.monotonic() + 12
        while reopened.pending_recoveries() or reopened.active_ebook_batches:
            assert time.monotonic() < deadline
            time.sleep(0.05)
    state = reopened.recover_books(payload)
    assert [len(item["tasks"]) for item in state["batches"]] == [5, 2, 2]
    blocked = state["batches"][0]["tasks"][0]
    assert blocked["recovery"]["phase"] == "blocked" and "更改" in blocked["recovery"]["reason"]
    retried = [task for batch in state["batches"][1:] for task in batch["tasks"]]
    assert [task["retry_of"] for task in retried] == ids[1:]
    assert [task["status"] for task in retried] == ["passed", "failed", "passed", "passed"]
    assert not reopened.data["source_cleanup"] and not reopened.pending_recoveries()


def test_automatic_recovery_stops_after_one_retry(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    data = b"# Recoverable read timeout\n"
    calls = []

    def timeout(*args, **kwargs):
        calls.append(args[0])
        raise TimeoutError(server.errno.ETIMEDOUT, "fixture temporary read timeout")

    monkeypatch.setattr(ebook_converter, "convert_ebook_to_package", timeout)
    task_id = app.import_file("example.md", io.BytesIO(data), len(data))["file"]["id"]
    app.start({"ids": [task_id], "auto_recover": True})
    deadline = time.monotonic() + 10
    for _ in range(5):
        while app.active_ebook_batches:
            assert time.monotonic() < deadline
            time.sleep(0.05)
        app.dispatch_next_batch()
    original, retry = app.state()["batches"]
    assert not original["auto_recover"] and not retry["auto_recover"]
    assert retry["retry_of"] == task_id and retry["tasks"][0]["status"] == "failed"
    assert original["auto_recovery_request_id"] == retry["tasks"][0]["recovery"]["request_id"]
    assert len(calls) == 2
    assert not app.pending_recoveries()


def test_markdown_with_missing_local_image_marks_needs_review(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    md_data = "# Markdown\n\n![缺失图](images/missing.png)\n".encode("utf-8")
    md_file = app.import_file("readme.md", io.BytesIO(md_data), len(md_data))["file"]
    app.start({"ids": [md_file["id"]], "auto_recover": True})
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        snapshot = app.state()
        if snapshot["batches"][0]["status"] not in server.ACTIVE:
            break
        time.sleep(0.05)
    task = snapshot["batches"][0]["tasks"][0]
    assert task["status"] == "needs-review"
    assert task["report"] is True
    assert task["can_retry"] is True
    assert "未附带" in (task["reason"] or "")
    app.dispatch_next_batch()
    batch, = app.state()["batches"]
    assert batch["auto_recovery_request_id"] is None and not app.pending_recoveries()

    # Retry creates a new single-book batch and marks old task superseded.
    retried_state = app.retry_book({"id": task["id"]})
    assert len(retried_state["batches"]) == 2
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        retried_state = app.state()
        if retried_state["batches"][1]["status"] not in server.ACTIVE:
            break
        time.sleep(0.05)
    assert retried_state["batches"][0]["tasks"][0]["superseded_by"] == retried_state["batches"][1]["tasks"][0]["id"]


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
def test_additional_formats_html_odt_rtf_doc_pptx_and_md_data_uri(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    b64 = base64.b64encode(PNG_1X1).decode()
    md_data = f"# 嵌入图\n\n![img](data:image/png;base64,{b64})\n".encode("utf-8")
    html_data = "<html><body><h1>HTML 章节</h1><p>内容段落。</p></body></html>".encode("utf-8")

    src_md = tmp_path / "src.md"
    src_md.write_text("# 样书标题\n\n正文内容。\n", encoding="utf-8")
    odt = tmp_path / "sample.odt"
    rtf = tmp_path / "sample.rtf"
    pptx = tmp_path / "slides.pptx"
    subprocess.run(["pandoc", str(src_md), "-o", str(odt)], check=True)
    subprocess.run(["pandoc", "-s", str(src_md), "-o", str(rtf)], check=True)
    subprocess.run(["pandoc", str(src_md), "-o", str(pptx)], check=True)

    inputs = [
        ("embedded.md", md_data),
        ("page.html", html_data),
        ("sample.odt", odt.read_bytes()),
        ("sample.rtf", rtf.read_bytes()),
        ("slides.pptx", pptx.read_bytes()),
    ]
    if ebook_converter.textutil_path():
        doc = tmp_path / "legacy.doc"
        html_src = tmp_path / "doc_src.html"
        html_src.write_bytes(html_data)
        subprocess.run([ebook_converter.textutil_path(), "-convert", "doc", "-output", str(doc), str(html_src)], check=True)
        inputs.append(("legacy.doc", doc.read_bytes()))

    ids = []
    for name, raw in inputs:
        ids.append(app.import_file(name, io.BytesIO(raw), len(raw))["file"]["id"])

    app.start({"ids": ids, "book_jobs": 2})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        snapshot = app.state()
        if snapshot["batches"][0]["status"] not in server.ACTIVE:
            break
        time.sleep(0.1)

    assert snapshot["batches"][0]["status"] == "completed"
    for task in snapshot["batches"][0]["tasks"]:
        assert task["status"] == "passed", f"{task['name']} failed: {task}"
        assert task["markdown"] is True and task["report"] is True
    md_task = next(t for t in snapshot["batches"][0]["tasks"] if t["name"] == "embedded.md")
    assert md_task["asset_count"] == 1


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
@pytest.mark.parametrize("has_marked_cover", [True, False])
def test_epub_stale_cover_metadata_requires_a_real_marked_replacement(tmp_path, has_marked_cover):
    source = tmp_path / "cover.epub"
    role = ' role="doc-cover"' if has_marked_cover else ""
    _make_epub_with_images(
        source,
        '<meta name="cover" content="cover.jpeg"/>',
        f'<figure><img src="../images/Actual.png" alt="Cover Image"{role}/></figure>'
        '<p>Chapter text.</p>',
        {"images/Actual.png": ("image/png", PNG_1X1)},
    )

    package, report = _convert_epub_fixture(source)

    assert report["adapter"] == "pandoc-epub"
    assert report["status"] == ("passed" if has_marked_cover else "needs-review")
    assert bool(report["review"]) == (not has_marked_cover)
    assert report["asset_count"] == 1
    assert (package / "reader/assets/Actual.png").read_bytes() == PNG_1X1
    markdown = (package / "reader/index.md").read_text()
    assert markdown.count("![Cover Image](assets/Actual.png)") == 1
    assert "Chapter text." in markdown


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
@pytest.mark.parametrize("has_image", [False, True], ids=["absent", "supplied"])
def test_epub_uses_the_exact_manifest_image_for_each_chapter(tmp_path, has_image):
    source = tmp_path / "missing.epub"
    _make_epub_with_images(
        source, "",
        '<p>Chapter text.</p><figure><img src="../images/ch1/FigA.jpg" alt="Target illustration"/>'
        '<figcaption>Original caption</figcaption></figure>',
        {
            "images/ch1/FigA.jpg": ("image/jpeg", JPG_1X1 if has_image else None),
            "images/ch2/FigA.jpg": ("image/jpeg", JPG_1X1 + b"neighboring image"),
        },
    )

    package, report = _convert_epub_fixture(source)

    assert report["adapter"] == "pandoc-epub"
    assert report["status"] == ("passed" if has_image else "needs-review")
    assert report["failures"] == []
    assert report["asset_count"] == int(has_image)
    markdown = (package / "reader/index.md").read_text()
    assert all(text in markdown for text in ["Chapter text.", "Target illustration", "Original caption"])
    if has_image:
        assert report["review"] == []
        assert (package / "reader/assets/FigA.jpg").read_bytes() == JPG_1X1
    else:
        assert report["review"] == [
            "EPUB 源文件缺少清单声明的图片（images/ch1/FigA.jpg），请补齐原始 EPUB 后再转换"
        ]


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
@pytest.mark.parametrize(
    "body, expected_html",
    [
        (
            '<div><!--<math><mi>x</mi></math>-->'
            '<img src="../images/Fig.png" alt="Equation"/></div>',
            r'<!--<math><mi>x</mi></math>-->\s*<p><img src="assets/Fig.png" alt="Equation"',
        ),
        (
            '<ol><li><p><span class="koboSpan">\nFirst step\n</span></p>'
            '<figure><span class="koboSpan">\n<img src="../images/Fig.png" alt="Illustrated step"/>\n'
            '</span></figure><p>Step caption</p></li><li>Second step</li></ol>',
            r'<ol[^>]*>\s*<li><p>First step</p>\s*<p><img src="assets/Fig.png" alt="Illustrated step"',
        ),
    ],
    ids=["leading-math-comment", "ordered-list-with-wrapped-spans"],
)
def test_epub_local_images_render_in_gfm(tmp_path, body, expected_html):
    source = tmp_path / "image.epub"
    _make_epub_with_images(source, "", body, {"images/Fig.png": ("image/png", PNG_1X1)})

    package, report = _convert_epub_fixture(source)

    assert report["adapter"] == "pandoc-epub"
    assert report["status"] == "passed"
    assert report["asset_count"] == 1
    assert report["checks"]["no_orphan_assets"] is True
    assert (package / "reader/assets/Fig.png").read_bytes() == PNG_1X1
    rendered = ebook_converter._run_pandoc(
        ["--from=gfm", "--to=html"], cwd=tmp_path,
        stdin_bytes=(package / "reader/index.md").read_bytes(),
    ).decode()
    assert re.search(expected_html, rendered), rendered


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
def test_epub_table_display_math_preserves_rows_and_following_image(tmp_path):
    source = tmp_path / "table-with-math.epub"
    # The second cell keeps the old GFM writer's closing fence from ending the code block.
    _make_epub_with_images(
        source, "",
        '<table><thead><tr><th>Reading</th><th>Method</th></tr></thead><tbody>'
        '<tr><td>Result '
        '<math xmlns="http://www.w3.org/1998/Math/MathML" display="block">'
        '<mi>x</mi><mo>=</mo><mn>314</mn></math></td><td>Computed</td></tr>'
        '<tr><td>Twenty</td><td>Observed</td></tr>'
        '</tbody></table><p>Chapter continues after the table.</p>'
        '<p><img src="../images/Fig.png" alt="Following illustration"/></p>',
        {"images/Fig.png": ("image/png", PNG_1X1)},
    )

    package, report = _convert_epub_fixture(source)

    assert report["adapter"] == "pandoc-epub"
    assert report["status"] == "passed", report["failures"] + report["review"]
    assert report["asset_count"] == 1
    assert report["checks"]["no_orphan_assets"] is True
    assert report["checks"]["referenced_assets_complete"] is True
    assert (package / "reader/assets/Fig.png").read_bytes() == PNG_1X1
    rendered = ebook_converter._run_pandoc(
        ["--from=gfm", "--to=html"], cwd=tmp_path,
        stdin_bytes=(package / "reader/index.md").read_bytes(),
    ).decode()
    table = re.search(r"<table\b[^>]*>(.*?)</table>", rendered, re.S)
    assert table, rendered
    rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", table[1], re.S)
    assert len(rows) == 3, rendered
    assert re.search(r"<th\b[^>]*>Reading</th>\s*<th\b[^>]*>Method</th>", rows[0]), rendered
    computed = re.search(r"<td\b[^>]*>(.*?)</td>\s*<td\b[^>]*>Computed</td>", rows[1], re.S)
    assert computed, rendered
    assert re.fullmatch(r"Result\s+x\s*=\s*314", re.sub(r"<[^>]+>", "", computed[1]).strip()), rendered
    assert re.search(r"<td\b[^>]*>Twenty</td>\s*<td\b[^>]*>Observed</td>", rows[2]), rendered
    assert "<p>Chapter continues after the table.</p>" in rendered[table.end():], rendered
    assert re.search(r'<img\b[^>]*\bsrc="assets/Fig\.png"', rendered[table.end():]), rendered


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
@pytest.mark.parametrize(
    "extra_file, missing_reference, expected_failure",
    [
        (None, False, None),
        ("unused.png", False, "unreferenced asset files in reader/assets: assets/unused.png"),
        ("code-only.png", False, "unreferenced asset files in reader/assets: assets/code-only.png"),
        (None, True, "missing or unsafe referenced image assets: assets/missing.png"),
    ],
    ids=["rendered-only", "unused-file", "code-only-file", "missing-rendered-file"],
)
def test_ebook_validator_checks_only_rendered_image_references(tmp_path, extra_file, missing_reference, expected_failure):
    source = tmp_path / "original.md"
    markdown = (
        "# Images\n\n![Shown](assets/shown.png)\n\n"
        "~~~markdown\n![Example](assets/code-only.png)\n~~~\n\n"
        "Use the literal `<img src=\"assets/inline-code.png\">` in an example.\n"
    )
    if missing_reference:
        markdown += "\n![Missing](assets/missing.png)\n"
    source.write_text(markdown, encoding="utf-8")
    package = tmp_path / "package"
    assets = package / "reader/assets"
    assets.mkdir(parents=True)
    (assets.parent / "index.md").write_text(markdown, encoding="utf-8")
    (assets / "shown.png").write_bytes(PNG_1X1)
    if extra_file:
        (assets / extra_file).write_bytes(PNG_1X1)

    report, referenced, hashes = ebook_converter.validate_ebook_package(
        source, package, format_id="md", adapter="markdown-native",
        source_sha256=ebook_converter.sha256_file(source), unit_count=1, unit_label="篇",
    )

    assert referenced == ["assets/shown.png"]
    assert hashes == {"assets/shown.png": hashlib.sha256(PNG_1X1).hexdigest()}
    assert report["asset_count"] == 1
    assert report["checks"]["no_orphan_assets"] == (extra_file is None)
    assert report["checks"]["referenced_assets_complete"] == (not missing_reference)
    assert report["status"] == ("failed" if expected_failure else "passed")
    assert report["failures"] == ([expected_failure] if expected_failure else [])


def _make_epub_with_images(path, metadata, body, images):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
        image_items = "".join(
            f'<item id="img{idx}" href="{href}" media-type="{media}"/>'
            for idx, (href, (media, _)) in enumerate(images.items())
        )
        archive.writestr(
            "OEBPS/content.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="u">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Image test</dc:title>'
            f'{metadata}</metadata><manifest>{image_items}'
            '<item id="chapter" href="text/ch.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="chapter"/></spine></package>',
        )
        archive.writestr(
            "OEBPS/text/ch.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Chapter</title></head>'
            f'<body>{body}</body></html>',
        )
        for href, (_, data) in images.items():
            if data is not None:
                archive.writestr(f"OEBPS/{href}", data)


def _convert_epub_fixture(source):
    package = source.parent / "package"
    report = ebook_converter.convert_ebook_to_package(
        source, package, format_id="epub", source_sha256=ebook_converter.sha256_file(source),
        original_name=source.name, unit_count=1, unit_label="章",
    )
    return package, report


def test_epub_orphan_asset_hold_reopens_only_for_old_conversion_revision(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    for title in ("Historical EPUB", "Current EPUB"):
        source = tmp_path / f"{title}.epub"
        make_epub(source, title=title)
        content = source.read_bytes()
        app.import_file(source.name, io.BytesIO(content), len(content))

    books = app.data["pending"]
    old_id, current_id = [book["id"] for book in books]
    batch = app.new_batch(books, 1)
    app.save(batches=[batch], pending=[])
    reason = "unreferenced asset files in reader/assets: assets/Fig.png"
    failures = {
        old_id: {"status": "failed", "reason": reason, "ebook_conversion_revision": 1},
        current_id: {"status": "failed", "reason": reason,
                     "ebook_conversion_revision": server.EPUB_CONVERSION_REVISION},
    }
    app.write_ebook_state(batch, failures)

    reopened = server.Preview(app.state_dir, app.output_root)
    old, current = reopened.state()["batches"][0]["tasks"]
    assert old["id"] == old_id and current["id"] == current_id
    assert old["status"] == current["status"] == "failed"
    assert old["can_retry"] and old["recovery_action"] == "retry" and not old.get("recovery_hold")
    assert current["recovery_hold"] and not current["can_retry"] and not current.get("recovery_action")
    assert not old["recovery_automatic"] and not current["recovery_automatic"]

    with pytest.raises(server.APIError) as held:
        reopened.recover_books({"ids": [current_id], "request_id": "a" * 32})
    assert held.value.payload["error"]["code"] == "recovery_on_hold"
    reopened.recover_books({"ids": [old_id, current_id], "request_id": "b" * 32})
    assert list(reopened.pending_recoveries()) == [old_id]
    assert reopened.read_ebook_state(batch) == failures


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
def test_link_epub_repair_only_after_validation_and_preserve_original(tmp_path):
    original, changed, repaired = [tmp_path / f"{name}.epub" for name in ("original", "changed", "repaired")]
    chapter = '<p>Original text</p><img src="../images/fig.png" alt="Example"/>'
    for source, body, data in (
        (original, chapter, None), (changed, chapter.replace("Original", "Other"), PNG_1X1),
        (repaired, chapter, PNG_1X1),
    ):
        _make_epub_with_images(source, "", body, {"images/fig.png": ("image/png", data)})
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    entries = app.import_paths({"paths": list(map(str, (original, changed, repaired)))})["imported"]
    old_id, mismatched_id, repaired_id = [item["file"]["id"] for item in entries]
    with running(server.Server(0, app)) as port:
        def link(new_id):
            request = Request(f"http://127.0.0.1:{port}{server.API}link-epub-repair",
                              data=json.dumps({"id": old_id, "repaired_id": new_id}).encode(),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        app.start({"ids": [old_id, mismatched_id, repaired_id], "book_jobs": 1})
        deadline = time.monotonic() + 10
        while app.active_ebook_batches:
            assert time.monotonic() < deadline
            time.sleep(0.05)
        old, old_package, _ = app.result(old_id)
        assert old["status"] == "needs-review"
        old_report = (old_package / server.REPORT).read_bytes()
        assert app.result(mismatched_id)[0]["status"] == "passed"
        with pytest.raises(HTTPError) as mismatch:
            link(mismatched_id)
        assert json.load(mismatch.value)["error"]["code"] == "epub_repair_mismatch"
        assert app.retries() == {}
        state = link(repaired_id)
        tasks = {row["id"]: row for batch in state["batches"] for row in batch["tasks"]}
        assert tasks[old_id]["superseded_by"] == repaired_id
        assert tasks[repaired_id]["replaces_source_of"] == old_id
        assert tasks[repaired_id]["status"] == "passed"
        assert tasks[repaired_id]["conversion_attempt_count"] == 1
        assert link(repaired_id) == state
        assert (old_package / server.REPORT).read_bytes() == old_report
    assert server.Preview(app.state_dir, app.output_root).retries() == {old_id: repaired_id}


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
def test_epub_pandoc_accepts_unsigned_zip_data_descriptors(tmp_path):
    class UnsignedZipStream(io.BytesIO):
        def seek(self, *args):
            raise OSError("stream cannot seek")

        def write(self, data):
            if len(data) == 16 and data.startswith(b"PK\x07\x08"):
                data = data[4:]
            return super().write(data)

    original = tmp_path / "standard.epub"
    make_epub(original)
    stream = UnsignedZipStream()
    expected = {}
    with zipfile.ZipFile(original) as book, zipfile.ZipFile(stream, "w") as streamed:
        for name in book.namelist():
            expected[name] = book.read(name)
            streamed.writestr(name, expected[name], compress_type=zipfile.ZIP_DEFLATED)
    source = tmp_path / "streamed.epub"
    payload = stream.getvalue()
    source.write_bytes(payload)
    with zipfile.ZipFile(source) as book:
        assert all(entry.flag_bits & 8 for entry in book.infolist())
        assert {name: book.read(name) for name in book.namelist()} == expected
    digest = hashlib.sha256(payload).hexdigest()

    package = tmp_path / "package"
    report = ebook_converter.convert_ebook_to_package(
        source, package, format_id="epub", source_sha256=digest,
        original_name=source.name, unit_count=2, unit_label="章",
    )

    assert report["adapter"] == "pandoc-epub"
    assert report["status"] == "passed"
    assert report["source_sha256"] == digest
    assert (package / "reader" / "index.md").is_file()
    assert source.read_bytes() == payload
    assert not list(tmp_path.glob(".ebook-stage-*"))


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
def test_epub_and_markdown_ignore_code_fences_and_escaped_image_syntax(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    epub = tmp_path / "security-guide.epub"
    with zipfile.ZipFile(epub, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="u">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Security</dc:title></metadata>'
            '<manifest>'
            '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="img1" href="images/fig.png" media-type="image/png"/>'
            '</manifest>'
            '<spine><itemref idref="ch1"/></spine>'
            '</package>',
        )
        archive.writestr(
            "OEBPS/ch1.xhtml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml">'
            '<body><h1>Chapter 1</h1>'
            '<p>![chart](chart)</p>'
            '<pre><code>&lt;img src=x onerror=alert(1)&gt;</code></pre>'
            '<p><img src="images/fig.png" alt="ok"/></p>'
            '</body></html>',
        )
        archive.writestr("OEBPS/images/fig.png", PNG_1X1)

    raw_epub = epub.read_bytes()
    epub_rec = app.import_file("security-guide.epub", io.BytesIO(raw_epub), len(raw_epub))["file"]
    md_bytes = (
        "# Code Note\n\n"
        "\\![escaped](image)\n\n"
        "```html\n<img src=x onerror=alert(1)>\n![sample](sample.png)\n```\n"
    ).encode("utf-8")
    md_rec = app.import_file("note.md", io.BytesIO(md_bytes), len(md_bytes))["file"]

    app.start({"ids": [epub_rec["id"], md_rec["id"]], "book_jobs": 2})
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        snapshot = app.state()
        if snapshot["batches"][0]["status"] not in server.ACTIVE:
            break
        time.sleep(0.05)

    assert snapshot["batches"][0]["status"] == "completed", snapshot
    by_name = {t["name"]: t for t in snapshot["batches"][0]["tasks"]}
    assert by_name["security-guide.epub"]["status"] == "passed"
    assert by_name["security-guide.epub"]["asset_count"] == 1
    assert by_name["note.md"]["status"] == "passed"
    assert by_name["note.md"]["asset_count"] == 0


@pytest.mark.skipif(ebook_converter.pandoc_path() is None, reason="requires Pandoc")
def test_epub_conversion_auto_normalizes_bullet_icons_and_preserves_callouts_and_equations(tmp_path):
    from PIL import Image

    def encode_img(size: tuple[int, int], fmt: str = "PNG") -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", size, color=(20, 20, 20)).save(buf, format=fmt)
        return buf.getvalue()

    epub = tmp_path / "bullet-book.epub"
    with zipfile.ZipFile(epub, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="u">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Cyber Agents</dc:title></metadata>'
            '<manifest>'
            '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="sq" href="images/sq.jpg" media-type="image/jpeg"/>'
            '<item id="tip" href="images/tip.png" media-type="image/png"/>'
            '<item id="eq" href="images/Equation7-9.jpg" media-type="image/jpeg"/>'
            '<item id="fig" href="images/fig1.png" media-type="image/png"/>'
            '</manifest>'
            '<spine><itemref idref="ch1"/></spine></package>',
        )
        archive.writestr(
            "OEBPS/ch1.xhtml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
            '<h1>Chapter 1</h1>'
            '<p>Steps:</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images" width="8" height="8"/> <strong>Step 1</strong>: First</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images" width="8" height="8"/> <strong>Step 2</strong>: Second</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images" width="8" height="8"/> <strong>Step 3</strong>: Third</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images" width="8" height="8"/> <strong>Step 4</strong>: Fourth</p>'
            '<p class="sq"><img src="images/sq.jpg" alt="Images" width="8" height="8"/> <strong>Step 5</strong>: Fifth</p>'
            '<p><img src="images/tip.png" alt="Tip"/> First tip.</p>'
            '<p>Intervening prose with inline math <img src="images/Equation7-9.jpg" alt="img"/> inside sentence.</p>'
            '<p><img src="images/tip.png" alt="Tip"/> Second tip.</p>'
            '<p>More prose.</p>'
            '<p><img src="images/tip.png" alt="Tip"/> Third tip.</p>'
            '<p><img src="images/fig1.png" alt="Architecture"/></p>'
            '</body></html>',
        )
        archive.writestr("OEBPS/images/sq.jpg", encode_img((8, 8), "JPEG"))
        archive.writestr("OEBPS/images/tip.png", encode_img((60, 78), "PNG"))
        archive.writestr("OEBPS/images/Equation7-9.jpg", encode_img((11, 32), "JPEG"))
        archive.writestr("OEBPS/images/fig1.png", encode_img((400, 300), "PNG"))

    info = ebook_converter.inspect_ebook(epub, epub.name)
    pkg = tmp_path / "pkg"
    report = ebook_converter.convert_ebook_to_package(
        epub,
        pkg,
        format_id=info["format"],
        source_sha256=info["sha256"],
        original_name=epub.name,
        unit_count=info["pages"],
        unit_label=info["unit_label"],
    )

    assert report["status"] == "passed"
    assert report["checks"]["no_orphan_assets"] is True
    assert report["checks"]["referenced_assets_complete"] is True
    assert report["asset_count"] == 3  # tip.png, Equation7-9.jpg, fig1.png (sq.jpg removed!)

    md = (pkg / "reader" / "index.md").read_text(encoding="utf-8")
    assert "sq.jpg" not in md
    assert "- **Step 1**: First\n- **Step 2**: Second\n- **Step 3**: Third\n- **Step 4**: Fourth\n- **Step 5**: Fifth" in md
    assert "assets/tip.png" in md
    assert "assets/Equation7-9.jpg" in md
    assert "assets/fig1.png" in md
    assert not (pkg / "reader" / "assets" / "sq.jpg").exists()

    norm = report["format_details"]["inline_icon_normalization"]
    assert norm["normalized_asset_count"] == 1
    assert norm["converted_occurrence_count"] == 5
    assert norm["removed_asset_count"] == 1
    assert norm["review_candidate_count"] == 1
    assert norm["review_candidates"][0]["asset"] == "assets/tip.png"
    assert (pkg / "evidence" / "inline-icon-normalization.json").is_file()


