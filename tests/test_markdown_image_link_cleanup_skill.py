from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
SKILL_ID = "clean-markdown-image-links"
TOOL_ID = "markdown-image-link-cleanup"


def load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def skill_entry() -> dict:
    return next(entry for entry in load_yaml(ROOT / "skill-registry.yaml")["skills"] if entry["id"] == SKILL_ID)


def run_registered_skill(source: Path, *args: str) -> tuple[int, dict]:
    python, *command = shlex.split(skill_entry()["entrypoint"])
    assert python == "python3"
    result = subprocess.run(
        [sys.executable, *command, "--source", str(source), *args],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    return result.returncode, json.loads(result.stdout)


def test_skill_dispatch_is_standalone_and_points_to_executable_tool():
    skill = skill_entry()
    tool = next(entry for entry in load_yaml(ROOT / "tool-registry.yaml")["tools"] if entry["id"] == TOOL_ID)
    contract = load_yaml(ROOT / skill["contract"])
    assert tool["used_by"] == [SKILL_ID]
    assert skill["contract"] == tool["contract"]
    assert shlex.split(skill["entrypoint"])[1:] == [tool["path"]]
    assert contract["entrypoint"] == tool["path"]
    for relative in (skill["path"], skill["acceptance"], contract["entrypoint"]):
        assert (ROOT / relative).is_file()

    runtime_specs = [
        ROOT / "workflow-registry.yaml",
        ROOT / "contracts/workflow-a-production-runtime-context.yaml",
        *(ROOT / "workflows").glob("*/workflow.yaml"),
    ]
    for spec in runtime_specs:
        body = spec.read_text(encoding="utf-8")
        assert all(value not in body for value in (SKILL_ID, TOOL_ID, tool["path"])), spec


def test_registered_entrypoint_preview_and_apply_stay_scoped(tmp_path: Path):
    reader = tmp_path / "reader"
    reader.mkdir()
    (reader / "same.png").write_bytes(b"outside the selected relative assets directory")
    (reader / "live.png").write_bytes(b"existing image")
    source = reader / "a.md"
    original = b"![missing](assets/same.png)\n![live](live.png)\n"
    source.write_bytes(original)
    sibling = reader / "b.md"
    sibling_original = b"![not requested as explicit single input](absent.png)\n"
    sibling.write_bytes(sibling_original)

    code, report = run_registered_skill(source)
    assert (code, report["status"], report["removed_count"]) == (0, "preview", 1)
    assert sorted(path.name for path in reader.iterdir()) == ["a.md", "b.md", "live.png", "same.png"]
    assert source.read_bytes() == original

    code, report = run_registered_skill(source, "--apply")
    assert (code, report["status"], report["removed_count"]) == (0, "applied", 1)
    backup = Path(report["files"][0]["backup"])
    assert backup.read_bytes() == original
    assert source.read_bytes() == b"\n![live](live.png)\n"
    assert sibling.read_bytes() == sibling_original
    assert (reader / "live.png").read_bytes() == b"existing image"


def test_batch_backup_conflict_blocks_other_writes(tmp_path: Path):
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    original = b"![broken](missing/image.png)\n"
    a.write_bytes(original)
    b.write_bytes(original)
    backup = tmp_path / "b.md.image-links.bak"
    backup.write_bytes(b"keep the existing backup")

    code, report = run_registered_skill(tmp_path, "--recursive", "--apply")

    assert (code, report["status"], report["removed_count"]) == (2, "failed", 0)
    assert a.read_bytes() == b.read_bytes() == original
    assert backup.read_bytes() == b"keep the existing backup"
    assert not (tmp_path / "a.md.image-links.bak").exists()


def test_container_definition_shadows_later_top_level_definition(tmp_path: Path):
    source = tmp_path / "copy.md"
    original = (
        b"> [pic]: present.svg\n\n[pic]: missing.svg\n\n![pic]\n"
        b"\n![known-broken](stray.png)\n"
    )
    source.write_bytes(original)
    (tmp_path / "present.svg").write_bytes(b"existing asset")

    code, report = run_registered_skill(source, "--apply")

    assert (code, report["removed_count"]) == (0, 1)
    assert report["files"][0]["unclassified_image_like_lines"] == [5]
    assert source.read_bytes() == original.replace(b"![known-broken](stray.png)", b"")


@pytest.mark.parametrize("mode", ["missing", "all"])
def test_nested_code_and_container_definition_title_are_protected(tmp_path: Path, mode: str):
    source = tmp_path / "copy.md"
    protected = (
        b"- > ~~~\n  > ![literal in code](missing.png)\n  > ~~~\n\n"
        b'> [pic]: present.svg\n>   "literal ![in a title](missing.png)"\n\n'
        b"![pic]\n\n"
    )
    source.write_bytes(protected + b"![known-broken](stray.png)\n")
    (tmp_path / "present.svg").write_bytes(b"existing asset")

    code, report = run_registered_skill(source, "--mode", mode, "--apply")

    assert (code, report["removed_count"]) == (0, 1)
    assert report["files"][0]["unclassified_image_like_lines"] == [2, 6, 8]
    assert source.read_bytes() == protected + b"\n"


def test_dedented_code_fence_opens_a_separate_protected_block(tmp_path: Path):
    source = tmp_path / "copy.md"
    protected = b"- ~~~\n  ![nested](gone.png)\n~~~\n![top-level](gone.png)\n~~~\n\n"
    source.write_bytes(protected + b"![known-broken](gone.png)\n")

    code, report = run_registered_skill(source, "--apply")

    assert (code, report["removed_count"]) == (0, 1)
    assert source.read_bytes() == protected + b"\n"


@pytest.mark.parametrize("mode", ["missing", "all"])
def test_image_removal_must_not_reclassify_adjacent_text_as_markdown_block(tmp_path: Path, mode: str):
    source = tmp_path / "copy.md"
    protected = (
        b"![broken](missing.png) # Chapter\n"
        b"> ![broken](missing.png) - not originally a list\n"
        b"![broken](missing.png) [ref]: some.png\n"
    )
    source.write_bytes(protected + b"![known-broken](stray.png) Caption\n")

    code, report = run_registered_skill(source, "--mode", mode, "--apply")

    assert (code, report["removed_count"]) == (0, 1)
    assert [ref["reason"] for ref in report["files"][0]["references"][:3]] == ["structure-risk"] * 3
    assert source.read_bytes() == protected + b" Caption\n"


@pytest.mark.parametrize("block", [b"***\n", b"Chapter\n=======\n"])
def test_reference_definitions_after_blocks_resolve_without_guessing_duplicates(tmp_path: Path, block: bytes):
    source = tmp_path / "copy.md"
    protected = block + b"[pic]: present.svg\n\n[pic]: missing.svg\n\n![pic]\n\n"
    source.write_bytes(protected + b"[single]: gone.png\n\n![single]\n")
    (tmp_path / "present.svg").touch()

    code, report = run_registered_skill(source, "--apply")

    assert (code, report["removed_count"]) == (0, 1)
    assert source.read_bytes() == protected + b"[single]: gone.png\n\n\n"


@pytest.mark.parametrize("mode", ["missing", "all"])
def test_skip_raw_html_blocks_and_keep_line_that_prevents_new_definition(tmp_path: Path, mode: str):
    source = tmp_path / "copy.md"
    protected = (
        b"<div>\n![HTML literal](missing.png)\n</div>\n\n"
        b"<pre>\n\n![raw literal](missing.png)\n</pre>\n\n"
        b"Intro\n![line keeps paragraph](missing.png)\n[pic]: present.svg\n\n[link][pic]\n\n"
    )
    source.write_bytes(protected + b"![known-broken](gone.png)\n")

    code, report = run_registered_skill(source, "--mode", mode, "--apply")

    assert (code, report["removed_count"]) == (0, 1)
    assert report["files"][0]["unclassified_image_like_lines"] == [2, 7]
    assert report["files"][0]["references"][0]["reason"] == "structure-risk"
    assert source.read_bytes() == protected + b"\n"


def test_parser_uses_effective_reference_target_even_when_lexical_target_differs(tmp_path: Path):
    source = tmp_path / "copy.md"
    protected = b"[first\nlabel]: present.svg\n\n[first label]: missing.svg\n\n![pic][first label]\n\n"
    source.write_bytes(protected + b"![known-broken](gone.png)\n")
    (tmp_path / "present.svg").touch()

    code, report = run_registered_skill(source, "--apply")

    assert (code, report["removed_count"]) == (0, 1)
    assert report["files"][0]["references"][0] == {
        "line": 6, "target": "missing.svg", "parser_target": "present.svg", "action": "keep", "reason": "existing-file",
    }
    assert source.read_bytes() == protected + b"\n"


@pytest.mark.parametrize("mode", ["missing", "all"])
def test_parser_does_not_edit_autolinks_or_activate_an_empty_list_item(tmp_path: Path, mode: str):
    source = tmp_path / "copy.md"
    protected = b"<https://example.invalid/![x](missing.png)>\n\nIntro\n![keeps block](gone.png)\n*\n\n"
    source.write_bytes(protected + b"![known-broken](gone.png)\n")

    code, report = run_registered_skill(source, "--mode", mode, "--apply")

    assert (code, report["removed_count"]) == (0, 1)
    assert report["files"][0]["unclassified_image_like_lines"] == [1]
    assert report["files"][0]["references"][0]["reason"] == "structure-risk"
    assert source.read_bytes() == protected + b"\n"


def test_missing_parser_fails_closed_before_backup(tmp_path: Path):
    source = tmp_path / "copy.md"
    original = b"![broken](missing.png)\n"
    source.write_bytes(original)
    result = subprocess.run(
        [sys.executable, "adapters/markdown_image_link_cleanup.py", "--source", str(source), "--apply"],
        cwd=ROOT, env={"PATH": str(tmp_path)}, capture_output=True, encoding="utf-8", timeout=20, check=False,
    )

    assert result.returncode == 2
    assert "Pandoc" in json.loads(result.stdout)["error"]
    assert source.read_bytes() == original
    assert not (tmp_path / "copy.md.image-links.bak").exists()
