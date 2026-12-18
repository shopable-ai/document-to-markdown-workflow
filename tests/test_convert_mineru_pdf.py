from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from adapters import mineru_pdf_runtime as runtime

CLI = Path(__file__).resolve().parents[1] / "adapters" / "convert_mineru_pdf.py"
requires_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="requires Pandoc")


@pytest.mark.parametrize("entry", ["python", "python3.12", "/bin/sh", "/usr/bin/env python"])
def test_large_pdf_command_respects_kit_entry_point(tmp_path: Path, entry: str) -> None:
    source = tmp_path / "book.pdf"
    kit = tmp_path / "mineru-kit"
    (tmp_path / "python").symlink_to(sys.executable)
    (tmp_path / "python3.12").symlink_to(sys.executable)
    python_entry = entry.startswith("python")
    interpreter = str(tmp_path / entry) if python_entry else entry
    kit.write_text(f"#!{interpreter}\n", encoding="utf-8")
    kit.chmod(0o755)
    with source.open("wb") as stream:
        stream.truncate(runtime.PDF_METADATA_INPUT_LIMIT)
        assert runtime.local_parse_command(str(kit), source) == [str(kit)]
        stream.truncate(runtime.PDF_METADATA_INPUT_LIMIT + 1)
    expected = [interpreter, runtime.__file__, str(kit)] if python_entry else [str(kit)]
    assert runtime.local_parse_command(str(kit), source) == expected


@pytest.mark.parametrize("case", ["size limit", "at limit", "suffix", "code", "message", "other error", "success"])
def test_large_pdf_metadata_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    class InvalidRequestError(Exception):
        code = "invalid_input" if case == "code" else "resource_limit"
        message = "Other resource limit" if case == "message" else "Metadata input exceeds 512 MiB"

    data = b"%PDF-1.7"
    suffix = "png" if case == "suffix" else "pdf"
    error = RuntimeError() if case == "other error" else InvalidRequestError()
    properties = object()
    source_context = object()
    calls = []

    def read_source_properties(value, extension, context):
        assert value is data and extension == suffix and context is source_context
        calls.append("original")
        if case != "success":
            raise error
        return properties

    @contextmanager
    def open_pdf(value):
        assert value is data
        calls.append("open")
        try:
            yield value
        finally:
            calls.append("close")

    def read_pdf_properties(document):
        assert document is data
        calls.append("read")
        return properties, ["test diagnostic"]

    def exercise_guard():
        assert parser.read_source_properties(data, suffix, source_context) is properties

    parser = SimpleNamespace(read_source_properties=read_source_properties, exercise_guard=exercise_guard)
    warnings = []
    logger = SimpleNamespace(
        info=lambda message: None,
        warning=lambda fmt, message: warnings.append(fmt.format(message)),
    )
    for name, module in {
        "docvortex.document.pdf": SimpleNamespace(PDFDocument=open_pdf),
        "docvortex.document.pdf.metadata": SimpleNamespace(read_pdf_properties=read_pdf_properties),
        "loguru": SimpleNamespace(logger=logger),
        "mineru.errors": SimpleNamespace(InvalidRequestError=InvalidRequestError),
        "mineru.parser": SimpleNamespace(mineru_parser=parser),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    kit = tmp_path / "mineru-kit"
    kit.write_text(
        "import sys\nfrom pathlib import Path\nfrom mineru.parser import mineru_parser\n"
        "assert sys.argv == [__file__, 'parse', 'book.pdf']\n"
        "assert Path(sys.path[0]) == Path(__file__).resolve().parent\n"
        "mineru_parser.exercise_guard()\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [runtime.__file__, str(kit), "parse", "book.pdf"])
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(runtime, "version", lambda package: "4.3.0")
    limit = len(data) if case == "at limit" else len(data) - 1
    monkeypatch.setattr(runtime, "PDF_METADATA_INPUT_LIMIT", limit)

    if case in {"size limit", "success"}:
        runtime._run_large_pdf_cli()
    else:
        with pytest.raises(type(error)) as caught:
            runtime._run_large_pdf_cli()
        assert caught.value is error
    assert calls == (["original", "open", "read", "close"] if case == "size limit" else ["original"])
    assert warnings == (["metadata_diagnostic: test diagnostic"] if case == "size limit" else [])


@pytest.mark.parametrize("installed", ["4.3.1", None])
def test_large_pdf_launcher_delegates_to_kit_without_pinned_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed: str | None,
) -> None:
    def version(package):
        assert package == "mineru"
        if installed is None:
            raise PackageNotFoundError(package)
        return installed

    def exec_kit(path, argv):
        assert path == kit
        assert argv == [kit, "parse", "book.pdf"]
        raise SystemExit(42)

    kit = str(tmp_path / "mineru-kit")
    monkeypatch.setattr(sys, "argv", [runtime.__file__, kit, "parse", "book.pdf"])
    monkeypatch.setattr(runtime, "version", version)
    monkeypatch.setattr(runtime.os, "execv", exec_kit)
    with pytest.raises(SystemExit) as stopped:
        runtime._run_large_pdf_cli()
    assert stopped.value.code == 42


def test_large_pdf_uses_launcher_from_the_mineru_environment(tmp_path: Path) -> None:
    source = tmp_path / "book.pdf"
    kit = tmp_path / "mineru-kit"
    python = tmp_path / "python"
    python.symlink_to(sys.executable)
    with source.open("wb") as stream:
        stream.truncate(runtime.PDF_METADATA_INPUT_LIMIT)
        assert runtime.local_parse_command(str(kit), source) == [str(kit)]
        stream.truncate(runtime.PDF_METADATA_INPUT_LIMIT + 1)
    assert runtime.local_parse_command(str(kit), source) == [str(kit)]
    kit.write_text(f"#!{python}\n", encoding="utf-8")
    kit.chmod(0o755)
    assert runtime.local_parse_command(str(kit), source) == [
        str(python), str(CLI.with_name("mineru_pdf_runtime.py")), str(kit),
    ]
    python.unlink()
    assert runtime.local_parse_command(str(kit), source) == [str(kit)]


def test_large_pdf_launcher_limits_alternate_metadata_reader_to_the_exact_error(monkeypatch):
    # Use a tiny buffer to exercise the subprocess hook without a 512 MiB fixture.
    data = b"%PDF-"
    properties = object()
    rejection = "Metadata input exceeds 512 MiB"

    class InvalidRequestError(Exception):
        def __init__(self, code, message):
            self.code, self.message = code, message

    def normal_reader(payload, suffix, context):
        if context is None:
            return "ordinary result"
        raise InvalidRequestError(*context)

    calls = []

    class PDFDocument:
        def __init__(self, payload):
            calls.append(payload)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    parser = SimpleNamespace(read_source_properties=normal_reader)
    ignore_log = lambda *_: None
    modules = {
        "docvortex.document.pdf": SimpleNamespace(PDFDocument=PDFDocument),
        "docvortex.document.pdf.metadata": SimpleNamespace(read_pdf_properties=lambda doc: (properties, [])),
        "loguru": SimpleNamespace(logger=SimpleNamespace(info=ignore_log, warning=ignore_log)),
        "mineru.errors": SimpleNamespace(InvalidRequestError=InvalidRequestError),
        "mineru.parser": SimpleNamespace(mineru_parser=parser),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(runtime, "PDF_METADATA_INPUT_LIMIT", len(data) - 1)
    monkeypatch.setattr(runtime, "version", lambda _: runtime.VERSION)
    monkeypatch.setattr(sys, "argv", ["runtime.py", "/local/mineru-kit", "parse", "book.pdf", "--pages", "all"])
    monkeypatch.setattr(sys, "path", sys.path.copy())

    def fake_cli(path, *, run_name):
        assert path == sys.argv[0] == "/local/mineru-kit" and run_name == "__main__"
        assert sys.argv[1:] == ["parse", "book.pdf", "--pages", "all"]
        read = parser.read_source_properties
        assert read(data, "pdf") == "ordinary result"
        assert read(data, "pdf", ("resource_limit", rejection)) is properties
        for payload, suffix, context in (
            (data[1:], "pdf", ("resource_limit", rejection)),
            (data, "epub", ("resource_limit", rejection)),
            (data, "pdf", ("other_error", rejection)),
            (data, "pdf", ("resource_limit", "Another size limit")),
        ):
            with pytest.raises(InvalidRequestError):
                read(payload, suffix, context)

    monkeypatch.setattr(runtime.runpy, "run_path", fake_cli)
    runtime._run_large_pdf_cli()
    assert calls == [data]


def run_conversion(tmp_path: Path, markdown: str, *, include_figure: bool) -> subprocess.CompletedProcess[str]:
    source = tmp_path / "书.pdf"
    source.write_bytes(b"%PDF-1.7\nfixture")
    staged_zip = tmp_path / "converter-output.zip"
    with ZipFile(staged_zip, "w") as archive:
        archive.writestr("markdown.md", markdown)
        archive.writestr("images/page_9_table_0.jpg", b"archive table crop")
        if include_figure:
            archive.writestr("images/chapter/figure.png", b"referenced figure")
    mineru = tmp_path / "mineru-kit"
    mineru.write_text("""#!/usr/bin/env python3
import os
import shutil
import sys
from pathlib import Path

args = sys.argv[1:]
assert args[0] == 'parse'
assert args[args.index('--format') + 1] == 'zip'
assert args[args.index('--pages') + 1] == '10'
assert '--remote' not in args and '--remote-url' not in args
assert Path(args[1]).is_absolute()
assert os.environ['MINERU_TELEMETRY_DISABLED'] == '1'
assert os.environ['HF_DEACTIVATE_ASYNC_LOAD'] == '1'
target = Path(args[args.index('--output') + 1])
shutil.copyfile(os.environ['MINERU_CONVERT_TEST_ZIP'], target)
for parent in {Path.cwd(), target.parent}:
    loose = parent / 'images'
    loose.mkdir(exist_ok=True)
    (loose / 'converter-side-effect.jpg').write_bytes(b'loose copy')
print('fake local conversion done')
""", encoding="utf-8")
    mineru.chmod(0o755)
    env={**os.environ, "MINERU_CONVERT_TEST_ZIP": str(staged_zip)}
    return subprocess.run(
        [sys.executable, str(CLI), "--mineru-kit", str(mineru), "--source", str(source),
         "--run-root", str(tmp_path / "output"), "--pages", "10"],
        env=env,
        capture_output=True, text=True, timeout=20, check=False,
    )


@pytest.mark.parametrize("with_figure", [False, True])
@requires_pandoc
def test_conversion_publishes_only_referenced_images_and_cleans_working_directory(tmp_path: Path, with_figure: bool) -> None:
    figure = "images/chapter/figure.png"
    markdown = f"# Book\n\n![Reading figure][figure]\n\n[figure]: {figure}\n" if with_figure else "# Text only\n"
    result = run_conversion(tmp_path, markdown, include_figure=with_figure)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    expected = {"reader/书.md", "evidence/raw.zip", "evidence/converter.log", "evidence/publication.json"}
    if with_figure:
        expected.add(f"reader/{figure}")
    output = tmp_path / "output"
    assert {p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()} == expected
    assert report["image_count"] == int(with_figure)
    assert report["archive_only_image_count"] == 1
    assert Path(report["markdown"]).read_text(encoding="utf-8") == markdown
    if with_figure:
        assert (output / "reader" / figure).read_bytes() == b"referenced figure"
    else:
        assert not (output / "reader/images").exists()
    assert Path(report["archive"]).read_bytes() == (tmp_path / "converter-output.zip").read_bytes()
    assert not list(tmp_path.glob(".mineru-conversion-*"))


@requires_pandoc
def test_missing_referenced_image_leaves_no_partial_run_or_loose_assets(tmp_path: Path) -> None:
    result = run_conversion(tmp_path, "# Book\n\n![Required](images/chapter/figure.png)\n", include_figure=False)
    assert result.returncode == 2
    assert "missing from the MinerU archive" in result.stderr
    assert not (tmp_path / "output").exists()
    assert not list(tmp_path.glob(".mineru-conversion-*"))


@requires_pandoc
def test_prose_markdown_image_syntax_publishes_without_failing(tmp_path: Path) -> None:
    markdown = "# Guide\n\nConverts `<img>` tags into Markdown images:![alt](src).\n\n![](images/chapter/figure.png)\n"
    result = run_conversion(tmp_path, markdown, include_figure=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["images"] == ["images/chapter/figure.png"]
    assert Path(report["markdown"]).read_text(encoding="utf-8") == markdown


@requires_pandoc
def test_default_processing_window_size_and_override(tmp_path: Path) -> None:
    source = tmp_path / "书.pdf"
    source.write_bytes(b"%PDF-1.7\nfixture")
    staged_zip = tmp_path / "converter-output.zip"
    with ZipFile(staged_zip, "w") as archive:
        archive.writestr("markdown.md", "# Book\n")
    mineru = tmp_path / "mineru-kit"
    mineru.write_text("""#!/usr/bin/env python3
import os
import shutil
import sys
from pathlib import Path

args = sys.argv[1:]
target = Path(args[args.index('--output') + 1])
shutil.copyfile(os.environ['MINERU_CONVERT_TEST_ZIP'], target)
print(os.environ.get('MINERU_PROCESSING_WINDOW_SIZE', ''))
""", encoding="utf-8")
    mineru.chmod(0o755)

    clean_env = {k: v for k, v in os.environ.items() if k != "MINERU_PROCESSING_WINDOW_SIZE"}
    clean_env["MINERU_CONVERT_TEST_ZIP"] = str(staged_zip)
    default_run = subprocess.run(
        [sys.executable, str(CLI), "--mineru-kit", str(mineru), "--source", str(source),
         "--run-root", str(tmp_path / "out-default"), "--pages", "all"],
        env=clean_env, capture_output=True, text=True, timeout=20, check=False,
    )
    assert default_run.returncode == 0, default_run.stderr
    assert (tmp_path / "out-default/evidence/converter.log").read_text(encoding="utf-8").strip() == "16"

    override_run = subprocess.run(
        [sys.executable, str(CLI), "--mineru-kit", str(mineru), "--source", str(source),
         "--run-root", str(tmp_path / "out-override"), "--pages", "all"],
        env={**clean_env, "MINERU_PROCESSING_WINDOW_SIZE": "32"},
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert override_run.returncode == 0, override_run.stderr
    assert (tmp_path / "out-override/evidence/converter.log").read_text(encoding="utf-8").strip() == "32"
