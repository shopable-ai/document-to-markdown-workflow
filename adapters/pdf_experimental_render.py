"""Bounded scan rendering for the isolated hybrid PDF experiment."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import selectors
import shutil
import struct
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Event

try:
    import pdf_disk_guard as disk_guard
    from pdf_task_guard import source_stat_signature
except ImportError:
    from . import pdf_disk_guard as disk_guard
    from .pdf_task_guard import source_stat_signature


POLICY = "full-page-scan-native-pixels-v1"
MAX_PIXELS = 32_000_000
MAX_EDGE = 8192
PLAN_FILE = "experiment-render-policy.json"
RECEIPT = "render.json"
IMAGE = "render.png"


@dataclass(frozen=True)
class RenderPlan:
    page: int
    dpi: int
    media_box: tuple[float, ...]
    crop_box: tuple[float, ...]
    rotation: int
    scan_pixels: tuple[int, int]
    scan_ppi: tuple[int, int]
    baseline_pixels: tuple[int, int]
    max_edge: int
    expected_pixels: tuple[int, int]

    @property
    def pixel_budget(self) -> int:
        return math.prod(self.expected_pixels)

    @property
    def byte_budget(self) -> int:
        return 4 * self.pixel_budget + 1024 * 1024

    def binding(self) -> dict:
        return json.loads(json.dumps({"policy": POLICY, **asdict(self)}))


def parse_plan(page: int, dpi: int, info: str, images: str) -> RenderPlan | None:
    """Select only an oversized, unrotated, uncropped, single-raster page."""
    prefix = rf"^Page\s+{page}\s+"
    rotation = re.search(prefix + r"rot:\s+([0-9]+)[ \t]*$", info, re.MULTILINE)
    boxes = []
    for name in ("MediaBox", "CropBox"):
        match = re.search(prefix + name + r":[ \t]+([^\n]+)$", info, re.MULTILINE)
        try:
            box = tuple(float(v) for v in match[1].split()) if match else ()
        except ValueError:
            return None
        if len(box) != 4 or not all(math.isfinite(v) for v in box):
            return None
        boxes.append(box)
    media, crop = boxes
    if not rotation or rotation[1] != "0" or media != crop or media[:2] != (0.0, 0.0):
        return None
    width, height = media[2:]
    if min(width, height) <= 0 or max(width, height) > 20_000:
        return None
    baseline = tuple(math.ceil(x * dpi / 72) for x in (width, height))
    if math.prod(baseline) <= MAX_PIXELS and max(baseline) <= MAX_EDGE:
        return None
    rows = [line.split() for line in images.splitlines() if re.match(r"^\s*[0-9]", line)]
    if len(rows) != 1:
        return None
    fields = rows[0]
    if len(fields) != 16 or fields[0] != str(page) or fields[2] != "image":
        return None
    try:
        scan_width, scan_height = int(fields[3]), int(fields[4])
        xppi, yppi = int(fields[12]), int(fields[13])
    except ValueError:
        return None
    if min(scan_width, scan_height, xppi, yppi) < 1 or abs(xppi - yppi) > 1:
        return None
    if any(not 0.99 <= r <= 1.01 for r in (
        scan_width * 72 / (xppi * width), scan_height * 72 / (yppi * height),
    )):
        return None
    edge = max(scan_width, scan_height)
    scale = edge / max(width, height)
    expected = tuple(edge if size == max(width, height) else math.ceil(size * scale) + 1
                     for size in (width, height))
    if (edge > MAX_EDGE or math.prod(expected) > MAX_PIXELS or edge >= max(baseline)
            or abs(scale * width - scan_width) > 2 or abs(scale * height - scan_height) > 2):
        return None
    return RenderPlan(page, dpi, media, crop, 0, (scan_width, scan_height), (xppi, yppi), baseline, edge, expected)


def probe(source: Path, page: int, dpi: int) -> RenderPlan | None:
    try:
        page_args = ["-f", str(page), "-l", str(page)]
        env = {**os.environ, "LC_ALL": "C"}
        info = subprocess.run(["pdfinfo", *page_args, "-box", str(source)],
                              capture_output=True, check=True, text=True, timeout=20, env=env)
        images = subprocess.run(["pdfimages", *page_args, "-list", str(source)],
                                capture_output=True, check=True, text=True, timeout=20, env=env)
        return parse_plan(page, dpi, info.stdout, images.stdout)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None  # Inconclusive geometry retains the baseline renderer.


def _sha(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _pixels(path: Path) -> tuple[int, int]:
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) != 24 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise ValueError("invalid experimental PNG header")
    return struct.unpack(">II", header[16:24])


def _copy_png(command: list[str], target: Path, byte_budget: int, timeout: int,
              stop: Event | None) -> None:
    deadline = time.monotonic() + timeout
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        assert process.stdout is not None
        try:
            with selectors.DefaultSelector() as ready, target.open("xb") as handle:
                ready.register(process.stdout, selectors.EVENT_READ)
                written = 0
                while True:
                    if stop is not None and stop.is_set():
                        raise InterruptedError("experimental PDF render cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("experimental PDF render timed out")
                    if not ready.select(min(0.25, remaining) if stop is not None else remaining):
                        continue
                    data = os.read(process.stdout.fileno(), 256 * 1024)
                    if not data:
                        break
                    if written + len(data) > byte_budget:
                        raise ValueError("experimental PNG exceeded the reserved byte budget")
                    handle.write(data)
                    written += len(data)
                if process.wait(timeout=max(0, deadline - time.monotonic())):
                    raise ValueError("Poppler experimental PNG render failed")
        finally:
            if process.poll() is None:
                process.kill()


def _check_size(plan: RenderPlan, pixels: tuple[int, int]) -> None:
    if (min(pixels) < 1 or max(pixels) != plan.max_edge or math.prod(pixels) > plan.pixel_budget
            or any(abs(a - b) > 2 for a, b in zip(pixels, plan.scan_pixels))):
        raise ValueError("experimental render disagrees with reserved page geometry")


def prepare(source: Path, source_sha: str, source_stamp: tuple, plan: RenderPlan,
            directory: Path, timeout: int, stop: Event | None = None) -> Path:
    """Render only into disposable scratch; never publish a page checkpoint."""
    if source_stamp != source_stat_signature(source):
        raise ValueError("experimental render source changed before rendering")
    image = directory / IMAGE
    receipt = directory / RECEIPT
    disk_guard.check(image, phase="experimental-render", page=plan.page, write_bytes=plan.byte_budget)
    executable = shutil.which("pdftoppm")
    if executable is None:
        raise ValueError("pdftoppm is unavailable")
    command = [executable, "-f", str(plan.page), "-l", str(plan.page), "-r", str(plan.dpi),
               "-scale-to", str(plan.max_edge), "-png", "-singlefile", str(source)]
    started = time.monotonic()
    try:
        _copy_png(command, image, plan.byte_budget, timeout, stop)
        elapsed = time.monotonic() - started
        pixels = _pixels(image)
        _check_size(plan, pixels)
        if source_stamp != source_stat_signature(source):
            raise ValueError("experimental render source changed during rendering")
        record = {"source": str(source), "source_sha256": source_sha, "plan": plan.binding(),
                  "source_stat": list(source_stamp), "argv": command, "sha256": _sha(image),
                  "size_bytes": image.stat().st_size, "pixels": list(pixels), "wall_seconds": elapsed}
        data = json.dumps(record, sort_keys=True) + "\n"
        disk_guard.check(receipt, phase="experimental-render-receipt", page=plan.page,
                         write_bytes=len(data.encode()))
        receipt.write_text(data, encoding="utf-8")
    except BaseException:
        image.unlink(missing_ok=True)
        receipt.unlink(missing_ok=True)
        raise
    return receipt


def verify(record: dict, *, source: Path, source_sha: str, source_stamp: tuple,
           page: int, dpi: int, image: Path) -> dict:
    if image.is_symlink() or not image.is_file():
        raise ValueError("missing or unsafe experimental render image")
    plan = record["plan"]
    if (record["source"] != str(source) or record["source_sha256"] != source_sha
            or record["source_stat"] != list(source_stamp) or plan["page"] != page or plan["dpi"] != dpi
            or plan["policy"] != POLICY):
        raise ValueError("experimental render input binding mismatch")
    pixels = _pixels(image)
    if (list(pixels) != record["pixels"] or max(pixels) != plan["max_edge"] or max(pixels) > MAX_EDGE
            or min(pixels) < 1 or math.prod(pixels) > MAX_PIXELS or image.stat().st_size != record["size_bytes"]
            or record["size_bytes"] > 4 * MAX_PIXELS + 1024 * 1024 or _sha(image) != record["sha256"]):
        raise ValueError("experimental render bytes do not match the receipt")
    return {"path": str(image), "sha256": record["sha256"], "size_bytes": record["size_bytes"],
            "pixel_width": pixels[0], "pixel_height": pixels[1], "dpi": dpi, "reused": False,
            "wall_seconds": record["wall_seconds"], "experimental_render": record}


def publish(receipt: Path, *, target: Path, **binding) -> dict:
    if (receipt.name != RECEIPT or receipt.is_symlink() or not receipt.is_file()
            or receipt.stat().st_size > 8192 or target.exists()):
        raise ValueError("experimental render receipt or destination is invalid")
    record = json.loads(receipt.read_text(encoding="utf-8"))
    image = receipt.with_name(IMAGE)
    verify(record, image=image, **binding)
    disk_guard.check(target, phase="experimental-render-publish", page=binding["page"])
    target.parent.mkdir(parents=True, exist_ok=True)
    os.link(image, target)  # Same filesystem; never replace an existing asset.
    image.unlink()
    return record
