#!/usr/bin/env python3
"""Take one bounded, read-only macOS performance sample; write JSON to stdout."""

import argparse
import ctypes as C
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def stamp():
    return {"utc": datetime.now(timezone.utc).isoformat(), "monotonic_ns": time.monotonic_ns()}


def command(*argv, timeout=4):
    reading = {"argv": argv, "start": stamp()}
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                                env={**os.environ, "LC_ALL": "C"})
        reading.update(exit_code=result.returncode, stdout=result.stdout, stderr=result.stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        reading["error"] = str(exc)
    reading["end"] = stamp()
    return reading


def core_ticks():
    lib = C.CDLL("/usr/lib/libSystem.B.dylib")
    host = lib.mach_host_self()
    count, size = C.c_uint(), C.c_uint()
    data = C.POINTER(C.c_uint)()
    # PROCESSOR_CPU_LOAD_INFO; four 32-bit cumulative ticks per logical CPU.
    error = lib.host_processor_info(host, 2, C.byref(count), C.byref(data), C.byref(size))
    task = C.c_uint.in_dll(lib, "mach_task_self_").value
    lib.mach_port_deallocate(task, host)
    reading = {"time": stamp()}
    if error:
        return {**reading, "mach_error": error}
    try:
        if size.value != 4 * count.value:
            return {**reading, "unexpected_tick_count": size.value, "cpu_count": count.value}
        return {**reading, "ticks": [data[i:i + 4] for i in range(0, size.value, 4)]}
    finally:
        lib.vm_deallocate(task, C.cast(data, C.c_void_p), C.c_size_t(size.value * 4))


def thermal_state():
    # Query the same coarse thermal level as ProcessInfo.thermalState; no sudo.
    reading = {"time": stamp()}
    try:
        C.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc = C.CDLL("/usr/lib/libobjc.A.dylib")
        lookup = objc.objc_getClass
        selector = objc.sel_registerName
        for fn in (lookup, selector):
            fn.argtypes, fn.restype = [C.c_char_p], C.c_void_p
        message = C.CFUNCTYPE(C.c_void_p, C.c_void_p, C.c_void_p)(("objc_msgSend", objc))
        responds = C.CFUNCTYPE(C.c_bool, C.c_void_p, C.c_void_p, C.c_void_p)(
            ("objc_msgSend", objc))
        get_state = C.CFUNCTYPE(C.c_long, C.c_void_p, C.c_void_p)(("objc_msgSend", objc))
        info = message(lookup(b"NSProcessInfo"), selector(b"processInfo"))
        state_selector = selector(b"thermalState")
        if not info or not responds(info, selector(b"respondsToSelector:"), state_selector):
            return {**reading, "error": "ProcessInfo.thermalState unavailable"}
        level = get_state(info, state_selector)
        return {**reading, "level": level,
                "state": {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}.get(level, "unknown")}
    except (OSError, AttributeError) as exc:
        return {**reading, "error": str(exc)}


def group_processes(pgid):
    # ucomm is the executable name only. Never request or emit command-line args.
    reading = command("/bin/ps", "-ax", "-o", "pid=,ppid=,pgid=,%cpu=,rss=,ucomm=")
    rows = []
    for line in reading.pop("stdout", "").splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) == 6 and fields[2] == str(pgid):
            pid, ppid, group, cpu, rss, name = fields
            rows.append(dict(pid=int(pid), ppid=int(ppid), pgid=int(group),
                             cpu_pct=float(cpu), rss_kib=int(rss), name=name))
    return {**reading, "rows": rows}


def active_work(packages, pids):
    result = {"time": stamp(), "records": [], "unreadable_count": 0}
    for package in packages:
        for path in (package / "evidence/collection-activity").glob("*.json"):
            try:
                event = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                # A completed phase can remove its record while we read it.
                result["unreadable_count"] += 1
                continue
            if isinstance(event, dict) and event.get("pid") in pids and event.get("work_id") == path.stem:
                result["records"].append({"package": package.name, "event": event})
    return result


def edge(args):
    group = group_processes(args.pgid)
    return {"processes": group,
            "activity": active_work(args.package, {row["pid"] for row in group["rows"]}),
            "vm_stat": command("/usr/bin/vm_stat"),
            "swap": command("/usr/sbin/sysctl", "vm.swapusage"),
            "thermal": thermal_state()}


def core_busy(first, last):
    a, b = first.get("ticks", []), last.get("ticks", [])
    if not a or len(a) != len(b):
        return None
    result = []
    for start, end in zip(a, b):
        user, system, idle, nice = [(x - y) % (1 << 32) for x, y in zip(end, start)]
        total = user + system + idle + nice
        result.append(round(100 * (total - idle) / total, 2) if total else None)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pgid", type=int, required=True, help="group to retain from ps")
    parser.add_argument("--disk-path", type=Path, required=True, help="existing volume path for df")
    parser.add_argument("--package", type=Path, action="append", default=[],
                        help="read this package's live stage markers; repeat for more packages")
    parser.add_argument("--seconds", type=int, choices=range(1, 6), default=2,
                        help="one iostat interval, 1 to 5 seconds (default: 2)")
    args = parser.parse_args()
    if sys.platform != "darwin" or args.pgid <= 0 or not args.disk_path.exists():
        parser.error("requires macOS, a positive PGID and an existing --disk-path")
    sample = {
        "schema": 1, "start": stamp(), "pgid": args.pgid, "interval_requested_s": args.seconds,
        "machine": command("/usr/sbin/sysctl", "hw.model", "hw.memsize", "hw.logicalcpu",
                           "kern.osrelease", "hw.nperflevels"),
        "disk_space": command("/bin/df", "-kP", str(args.disk_path.resolve())),
        "before": edge(args),
    }
    first = core_ticks()
    # Printed report 1 is the since-boot average; report 2 is the sampled interval.
    sample["disk_io"] = command("/usr/sbin/iostat", "-d", "-w", str(args.seconds), "-c", "2",
                                timeout=args.seconds + 4)
    last = core_ticks()
    sample.update(after=edge(args), cpu={"tick_columns": ["user", "system", "idle", "nice"],
                                         "before": first, "after": last,
                                         "busy_pct_by_logical_cpu": core_busy(first, last)},
                  memory_pressure=command("/usr/bin/memory_pressure", "-Q"),
                  pmset_therm=command("/usr/bin/pmset", "-g", "therm"), end=stamp())
    json.dump(sample, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
