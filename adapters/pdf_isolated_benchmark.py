#!/usr/bin/env python3
"""Run one explicitly admitted, offline Mac hybrid PDF experiment arm."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Callable

if __package__:
    from . import lan_pdf_markdown_batch as batch, pdf_resource_slots as slots
else:
    import lan_pdf_markdown_batch as batch
    import pdf_resource_slots as slots


PRODUCTION_RUN_ID = "collection-905d55eb6666933668b8d862"
INACTIVE = {"paused", "cancelled", "failed", "budget-exhausted", "completed", "needs-review"}
DISK_FLOOR_BYTES = 2 * 1024 ** 3


def _production_task_root() -> Path:
    return Path.home() / ".codex" / "background-tasks" / PRODUCTION_RUN_ID


def _require_dead(target: int, probe, label: str) -> None:
    try:
        probe(target, 0)
    except ProcessLookupError:
        return
    raise slots.ExperimentAdmissionError(f"production {label} {target} still exists")


def _verify_production_inactive() -> dict:
    """Read directly: the status CLI can transition a stale task to failed."""
    task_root = _production_task_root()
    production = slots.production_collection_root()
    run_root = production / "hybrid"
    state = json.loads((task_root / "progress-current.json").read_text(encoding="utf-8"))
    if (not isinstance(state, dict) or state.get("run_id") != PRODUCTION_RUN_ID
            or state.get("task_type") != "pdf-collection"
            or state.get("run_root") != str(run_root)
            or state.get("output_root") != str(production.parent)
            or state.get("status") not in INACTIVE):
        raise slots.ExperimentAdmissionError("production collection identity or inactive state is unverified")
    pid, pgid, token = state.get("pid"), state.get("process_group_id"), state.get("worker_token")
    if (type(pid) is not int or pid <= 0 or type(pgid) is not int or pgid <= 0
            or not isinstance(token, str) or not token):
        raise slots.ExperimentAdmissionError("production worker identity is incomplete")
    _require_dead(pid, os.kill, "PID")
    _require_dead(pgid, os.killpg, "process group")
    processes = subprocess.run(["/bin/ps", "-ww", "-axo", "pid=,command="], capture_output=True,
                               text=True, check=True, timeout=10)
    seen_self = False
    for line in processes.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            raise slots.ExperimentAdmissionError("could not parse the complete process snapshot")
        member, command = int(parts[0]), parts[1]
        if member == os.getpid():
            seen_self = True
            continue
        if token in command or any(str(anchor) in command for anchor in (production, task_root)):
            raise slots.ExperimentAdmissionError(f"possible residual production process: PID {member}")
    if not seen_self:
        raise slots.ExperimentAdmissionError("process snapshot did not include the experiment supervisor")
    # Check the registered source writers too, without cleaning stale metadata.
    manifest = json.loads((run_root / "manifest.json").read_text(encoding="utf-8"))
    registrations = manifest.get("run_roots") if isinstance(manifest, dict) else None
    if (not isinstance(registrations, dict) or type(state.get("expected_sources")) is not int
            or len(registrations) != state["expected_sources"] or not registrations):
        raise slots.ExperimentAdmissionError("production package registration is incomplete")
    for registered in registrations.values():
        package = batch._owned_package_root(run_root, registered["path"])
        try:
            owners = list((package / ".pdf-task-locks").iterdir())
        except FileNotFoundError:
            continue
        for path in owners:
            if path.suffix != ".json":
                continue
            owner = json.loads(path.read_text(encoding="utf-8"))
            owner_pid = owner.get("pid") if isinstance(owner, dict) else None
            if type(owner_pid) is not int or owner_pid <= 0:
                raise slots.ExperimentAdmissionError(f"invalid production source lock: {path}")
            _require_dead(owner_pid, os.kill, "source writer PID")
    return state


def _load_sources(source_list: Path, *, slot_count: int, variant: str,
                  local_ocr_jobs: int | None) -> tuple[list[batch.SourceEntry], list[int]]:
    paths: dict[Path, None] = {}
    for line in source_list.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        path = Path(line)
        if not path.is_absolute() or path.suffix.lower() != ".pdf":
            raise ValueError(f"expected an absolute PDF path: {path}")
        paths[path.resolve(strict=True)] = None
    if len(paths) != 1 and len(paths) < 6:
        raise ValueError("an arm requires one long PDF or at least six distinct PDFs")
    if slot_count == 5 and (variant != "A" or local_ocr_jobs is not None):
        raise ValueError("the 5-slot arm requires variant A and the full page budget")
    if local_ocr_jobs is not None and (local_ocr_jobs != 1 or len(paths) != 1):
        raise ValueError("--local-ocr-jobs 1 is only supported for a single book")
    if variant in {"B", "C"} and local_ocr_jobs != 1:
        raise ValueError(f"variant {variant} requires one book and --local-ocr-jobs 1 at 4 slots")
    entries = batch.entries_from_paths(list(paths), source_root=None, route="hybrid")
    counts = [batch._pdf_page_count(entry.source) for entry in entries]
    if any(count < 1 for count in counts):
        raise ValueError("each PDF must have a positive page count")
    if len(counts) == 1 and local_ocr_jobs is None and counts[0] < 300:
        raise ValueError("single-book slot comparisons require at least 300 pages")
    return entries, counts


def run_arm(args: argparse.Namespace) -> tuple[int, dict]:
    interrupted = False

    def stop(_signum, _frame):
        # Only record intent in the handler. Worker threads drain their groups.
        nonlocal interrupted
        interrupted = True

    previous_handler = signal.signal(signal.SIGTERM, stop)
    try:
        return _run_arm(args, lambda: interrupted)
    finally:
        signal.signal(signal.SIGTERM, previous_handler)


def _run_arm(args: argparse.Namespace, cancelled: Callable[[], bool]) -> tuple[int, dict]:
    if sys.platform != "darwin":
        raise slots.ExperimentAdmissionError("offline PDF experiments run only on macOS")
    output = args.output_root.expanduser().absolute()
    if output != output.resolve() or os.path.lexists(output) or not output.parent.is_dir():
        raise ValueError("--output-root must be new, without symlinks, under an existing directory")
    for protected in (slots.production_collection_root().parent, _production_task_root().parent,
                      slots.machine_slot_root()):
        if (output.is_relative_to(protected) or protected.is_relative_to(output)
                or (protected.exists() and any(parent.samefile(protected) for parent in output.parents))):
            raise ValueError(f"arm output overlaps a production directory: {protected}")
    for name in (slots.MANAGED_ATTEMPT_ENV, slots.MANAGED_PACKAGE_ENV, slots.MANAGED_PAGE_JOBS_ENV,
                 slots.MANAGED_LOCAL_CHILD_ENV, *slots.SLOT_ENV_VARS.values(),
                 batch.disk_guard.ENV, batch.disk_guard.COLLECTION_PAUSE_ENV):
        if name in os.environ:
            raise slots.ExperimentAdmissionError(f"inherited conversion environment is unsafe: {name}")
    arm_root = output / "hybrid"
    with slots.offline_experiment_lease(slots=args.slots, variant=args.variant, batch_root=arm_root):
        state = _verify_production_inactive()
        entries, counts = _load_sources(args.source_list, slot_count=args.slots, variant=args.variant,
                                        local_ocr_jobs=args.local_ocr_jobs)
        tessdata = Path(args.tessdata_dir or state["scan_tessdata_dir"]).expanduser().resolve(strict=True)
        for language in ("chi_sim", "eng"):
            model = tessdata / f"{language}.traineddata"
            if not model.is_file() or not model.stat().st_size:
                raise ValueError(f"missing or empty Tesseract model: {model}")
        if cancelled():
            return 143, {"status": "cancelled", "halt_reason": batch.EXPERIMENT_CANCELLED}
        output.mkdir(mode=0o700)
        started = time.monotonic()
        previous_tessdata = os.environ.get("TESSDATA_PREFIX")
        os.environ["TESSDATA_PREFIX"] = str(tessdata)
        try:
            code, result = batch.run_batch(entries, batch_root=arm_root, origin={
                "mode": "offline-mac-experiment", "variant": args.variant, "slots": args.slots,
                "source_list": str(args.source_list.resolve()), "page_counts": counts,
                "scan_tessdata_dir": str(tessdata),
            }, config={
                "pages": "all", "evidence_level": "compact", "batch_size": 1,
                "timeout_seconds": args.timeout_seconds, "disk_floor_bytes": DISK_FLOOR_BYTES,
                "local_ocr_jobs": args.local_ocr_jobs,
            }, experiment_cancelled=cancelled)
        finally:
            if previous_tessdata is None:
                os.environ.pop("TESSDATA_PREFIX", None)
            else:
                os.environ["TESSDATA_PREFIX"] = previous_tessdata
        return code, {**result, "variant": args.variant, "slots": args.slots,
                      "wall_seconds": time.monotonic() - started}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Use fresh arm roots for each pair in AB, BA, BA, AB order. For 4/5, keep variant A "
        "and omit --local-ocr-jobs; use one 300+ page PDF or at least six distinct PDFs. "
        "For A/B and B/C comparisons, use 4 slots and one complete PDF with --local-ocr-jobs 1."
    ))
    parser.add_argument("--slots", type=int, choices=(4, 5), required=True)
    parser.add_argument("--variant", choices=("A", "B", "C"), required=True)
    parser.add_argument("--source-list", type=Path, required=True, help="ordered list of absolute PDF paths")
    parser.add_argument("--output-root", type=Path, required=True, help="new directory for this arm only")
    parser.add_argument("--local-ocr-jobs", type=int, choices=(1,), help="single-book A/B/C control")
    parser.add_argument("--tessdata-dir", type=Path, help="default: registered production language data")
    parser.add_argument("--timeout-seconds", type=int, default=7200)
    args = parser.parse_args(argv)
    if args.timeout_seconds < 1:
        parser.error("--timeout-seconds must be positive")
    try:
        code, result = run_arm(args)
    except (OSError, KeyError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "refused", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
