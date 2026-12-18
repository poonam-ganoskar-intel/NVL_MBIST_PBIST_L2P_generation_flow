"""Shared folder layout, EBB discovery, reference lookup, step timing, and next-step messages for the EBB flow scripts."""

import csv
import functools
import glob
import os
import re
import subprocess
import sys
import time

LAYOUT = ("query_net", "fc_extract", "rtl_to_ebb_array_list", "udl", "l2p", "l2r")
STEP_LABELS = (("query_net", "Query net"), ("fc_extract", "FC extract"), ("rtl_to_ebb_array_list", "Array list (RTL-to-EBB mapping)"),
               ("udl", "UDL"), ("l2p", "L2P"))
TIMING_FILE = "flow_timing.csv"
SUMMARY_FILE = "flow_summary.md"
RUNTIME_DIR = "runtime"
_state = {}
SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\-]+$")
BITMAP_SUFFIXES = ("_mbist.map", ".bitmap", ".map")
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def script_command(name):
    return f'python "{os.path.join(SCRIPT_DIR, name)}"'


def run_script(name, arguments):
    """Run one of the generator scripts with this Python and return its exit code."""
    return subprocess.call([sys.executable, os.path.join(SCRIPT_DIR, name), *map(str, arguments)])


def add_flow_args(parser):
    parser.add_argument("-bitmap_path", required=True,
                        help="Shared input folder that holds the EBB bitmaps; the flow folders are created next to it")
    parser.add_argument("-root", help="Flow root (default: parent of -bitmap_path)")
    parser.add_argument("-ebb", nargs="*", help="EBB names (default: the EBB list or bitmaps found in -bitmap_path)")
    parser.add_argument("-list", help="Text file with one EBB name per line")


def strip_bitmap_suffix(name):
    for suffix in BITMAP_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


DOMAINS = ("core", "uncore", "ccf", "sram", "cma")


def bitmap_ebbs(bitmap_path):
    return sorted({strip_bitmap_suffix(os.path.basename(path))
                   for path in glob.glob(os.path.join(bitmap_path, "**", "*"), recursive=True)
                   if os.path.isfile(path) and path.endswith(BITMAP_SUFFIXES)})


def ebb_list_path(folder, domain=""):
    return os.path.join(folder, f"{domain}_ebb.list" if domain else "ebb.list")


def write_ebb_list(folder, domain, names):
    """Write <domain>_ebb.list (or ebb.list without a domain) in the bitmap folder, one EBB per line."""
    path = ebb_list_path(folder, domain)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("".join(f"{name}\n" for name in names))
    return path


def discover_ebbs(bitmap_path, bitmaps_first=False):
    lists = sorted(set(glob.glob(os.path.join(bitmap_path, "*.list")) + glob.glob(os.path.join(bitmap_path, "*bitmap_list.txt"))))
    names = bitmap_ebbs(bitmap_path)
    if bitmaps_first and names:
        return names, f"bitmap files in {bitmap_path}"
    if len(lists) == 1:
        return read_list(lists[0]), f"list file {lists[0]}"
    return names, f"bitmap files in {bitmap_path}"


def read_list(path):
    with open(path, encoding="utf-8-sig") as handle:
        return [line.strip() for line in handle if line.strip() and not line.startswith("#")]


def resolve_flow(args, create=True, bitmaps_first=False):
    """Set args.bitmap_path, args.root, args.ebbs and create the flow folders."""
    args.bitmap_path = os.path.abspath(args.bitmap_path)
    if not os.path.isdir(args.bitmap_path):
        raise SystemExit(f"Bitmap path not found: {args.bitmap_path}")
    args.root = os.path.abspath(args.root) if args.root else os.path.dirname(args.bitmap_path)
    names = list(args.ebb or [])
    source = "-ebb"
    if args.list:
        names += read_list(args.list)
        source = "-ebb/-list"
    if not names:
        names, source = discover_ebbs(args.bitmap_path, bitmaps_first)
    names = [strip_bitmap_suffix(name) for name in names]
    bad = [name for name in names if not SAFE_NAME.match(name)]
    if bad:
        raise SystemExit(f"Unsafe EBB name(s): {', '.join(bad)}")
    args.ebbs = list(dict.fromkeys(names))
    if not args.ebbs:
        raise SystemExit("No EBB found; give -ebb, -list, or put a .list file or bitmaps in the bitmap path")
    if create:
        is_atom_cma = (getattr(args, "domain", None) == "cma" or
                       getattr(args, "keyword_set", None) == "CMA")
        for folder in LAYOUT:
            if folder == "rtl_to_ebb_array_list" and is_atom_cma:
                continue
            path = mapping_root(args) if folder == "rtl_to_ebb_array_list" else os.path.join(args.root, folder)
            os.makedirs(path, exist_ok=True)
    _state.update(root=args.root, ebbs=len(args.ebbs), args=args)
    print(f"Flow root   : {args.root}")
    print(f"Bitmap path : {args.bitmap_path}")
    print(f"EBBs ({len(args.ebbs)}) from {source}: {', '.join(args.ebbs)}")
    return args


def folder(args, name):
    return os.path.join(args.root, name)


def runtime_file(root, filename):
    return os.path.join(root, RUNTIME_DIR, filename)


def mapping_root(args):
    return folder(args, "rtl_to_ebb_array_list")


def mapping_files(args, ebb):
    root = mapping_root(args)
    flat = sorted(glob.glob(os.path.join(root, f"{ebb}_*_rtl_path.csv")))
    if flat:
        return flat
    return sorted(glob.glob(os.path.join(root, ebb, "*_rtl_path.csv")))


def find_references(root, dft_summary=None, ram_reference=None):
    """Return {label: path or None} for the DFT summary and RAM reference CSV used by the RTL mapping step."""
    dft = dft_summary or next(iter(sorted(glob.glob(os.path.join(root, "*.dftSummary")))), None)
    ram = ram_reference or next(iter(sorted(glob.glob(os.path.join(root, "*ram_list*.csv")))), None)
    return {"DFT summary": dft if dft and os.path.isfile(dft) else None,
            "RAM reference CSV": ram if ram and os.path.isfile(ram) else None}


def next_step(title, lines):
    print()
    print("=" * 78)
    print(f"NEXT STEP: {title}")
    for line in lines:
        print(f"  {line}")
    print("=" * 78)


def timed(step):
    """Decorator for a step's main(): append its run time under <root>/runtime/, including failures."""
    def decorate(func):
        @functools.wraps(func)
        def wrapper():
            started, status = time.time(), "failed"
            try:
                func()
                status = "ok"
            except SystemExit as stop:
                status = "ok" if stop.code in (None, 0) else "failed"
                raise
            finally:
                if _state.get("root"):
                    record_step(_state["root"], step, started, _state["ebbs"], status)
                    if step == "l2p" and status == "ok":
                        write_flow_summary(_state["args"])
        return wrapper
    return decorate


def reset_timing(root):
    """Start a new flow: forget the times of earlier runs."""
    path = runtime_file(root, TIMING_FILE)
    if os.path.isfile(path):
        os.remove(path)


def record_step(root, step, started, ebbs, status):
    path = runtime_file(root, TIMING_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    row = (step, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)), f"{(time.time() - started) / 60:.3f}", ebbs, status)
    for attempt in range(5):  # the share can fail transiently
        try:
            new = not os.path.isfile(path)
            with open(path, "a", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                if new:
                    writer.writerow(("step", "started", "minutes", "ebbs", "status"))
                writer.writerow(row)
            return
        except OSError:
            time.sleep(3)
    print(f"Could not record the time of {step} in {path}")


def record_ebb_l2p_timing(root, ebb, started, minutes, status, expected, generated, files, mapped_bits):
    runtime = os.path.join(root, "runtime")
    os.makedirs(runtime, exist_ok=True)
    path = os.path.join(runtime, "l2p_by_ebb.csv")
    row = (ebb, started, f"{minutes:.3f}", status, expected, generated, files, mapped_bits)
    new = not os.path.isfile(path)
    with open(path, "a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if new:
            writer.writerow(("EBB", "started", "minutes", "status", "memories_expected",
                             "memories_generated", "l2p_files", "mapped_bits"))
        writer.writerow(row)


def count_rows(path, header=True):
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return sum(1 for row in csv.reader(handle) if row) - (1 if header else 0)


def write_flow_summary(args):
    """Print and save per-EBB counts and timings under runtime/."""
    root = args.root
    runs = {}
    path = runtime_file(root, TIMING_FILE)
    if os.path.isfile(path):
        with open(path, encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                runs.setdefault(row["step"], []).append(row)
    lines = [f"EBBs: {len(args.ebbs)}", f"Bitmap path: {args.bitmap_path}", "",
             "| EBB | Instances found (query net) | FC extract rows | Array list rows | UDL rows | L2P files |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for ebb in args.ebbs:
        rtl = mapping_files(args, ebb)
        udl = os.path.join(root, "udl", ebb, f"{ebb}_udl_AI.csv")
        if not os.path.isfile(udl):
            udl = os.path.join(root, "udl", ebb, "UDL_AI.csv")
        cells = [count_rows(os.path.join(root, "query_net", ebb, f"{ebb}_cells.csv")),
                 count_rows(os.path.join(root, "fc_extract", ebb, f"{ebb}_fc_extract.csv")),
                 count_rows(rtl[0]) if rtl else None,
                 count_rows(udl, header=False) if os.path.isfile(udl) else None,
                 len(glob.glob(os.path.join(root, "l2p", ebb, "*.txt")))]
        lines.append(f"| {ebb} | " + " | ".join("n/a" if value is None else str(value) for value in cells) + " |")
    lines += ["", "| Step | Time (min) | Runs | Status |", "| --- | ---: | ---: | --- |"]
    total = 0.0
    for key, label in STEP_LABELS:
        rows = runs.get(key, [])
        if not rows:
            lines.append(f"| {label} | not recorded | 0 | |")
            continue
        minutes = sum(float(row["minutes"]) for row in rows)
        total += minutes
        lines.append(f"| {label} | {minutes:.2f} | {len(rows)} | {rows[-1]['status']} |")
    lines.append(f"| Total | {total:.2f} | | |")
    lines += ["", "Time is the sum of all runs of a step since the last fresh query net run; a step run more than once (for example a resumed query net) counts every run."]
    text = "\n".join(lines) + "\n"
    summary_path = runtime_file(root, SUMMARY_FILE)
    os.makedirs(os.path.dirname(summary_path), exist_ok=True)
    with open(summary_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print()
    print(text)
    print(f"Saved to {summary_path}")
