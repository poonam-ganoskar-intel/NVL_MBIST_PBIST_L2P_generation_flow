#!/usr/bin/env python3
"""Run the selected NVL L2P flow using explicit domain-specific collateral."""

import argparse
import csv
import datetime
import glob
import getpass
import os
import re
import shlex
import subprocess
import sys
from collections import defaultdict
from types import SimpleNamespace

import atom_pbist_l2p
import ebb_flow


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "..", "NVLS28C_N2P_L2P_db", "L2P_generation", "L2P_generation_results"))
DEFAULT_COLLATERAL_ROOT = os.path.join(os.path.dirname(PROJECT_ROOT), "input_collaterals")

COLLATERAL_DOMAINS = {
    "ccf": "ccf",
    "core": "core",
    "uncore": "uncore",
    "atom-cma": "atom_cma",
    "atom-rf": "atom_rf",
}
BITMAP_MODES = {"ccf": ("ccf", "ccf"), "core": ("core", "sram"), "uncore": ("uncore", "uncore")}
DFT_SUMMARY_NAME = "cdie_816_n2p_reference.dftSummary"
RAM_REFERENCE_NAME = "nvl_816_n2p_r0_ram_list_reference.csv"


def bitmap_names(bitmap_dir, domain):
    if domain == "atom-cma":
        suffix = "_bitmap.csv"
        names = set()
        for root, _, files in os.walk(bitmap_dir):
            names.update(name[:-len(suffix)] for name in files if name.endswith(suffix))
        return names
    return set(ebb_flow.bitmap_ebbs(bitmap_dir))


def resolve_bitmaps(bitmap_dir, domain, requested):
    available = bitmap_names(bitmap_dir, domain)
    if not requested or any(name.lower() == "all" for name in requested):
        raise ValueError("Provide explicit bitmap/EBB names; 'all' is not accepted.")
    resolved = []
    for value in requested:
        name = os.path.basename(value)
        if domain == "atom-cma" and name.endswith("_bitmap.csv"):
            name = name[:-len("_bitmap.csv")]
        else:
            name = ebb_flow.strip_bitmap_suffix(name)
        if name not in available:
            raise ValueError(f"Selected bitmap/EBB was not found in {bitmap_dir}: {value}")
        if name not in resolved:
            resolved.append(name)
    return resolved


def bitmap_args(args, selected):
    return ["-bitmap_path", args.bitmap_dir, "-root", args.results_dir, "-ebb", *selected]


def avalon_args(args):
    return ["-dp", args.dp, "-maskview_pid", str(args.maskview_pid), "-host", args.maskview_host,
            "-key", args.ssh_key, "-user", args.user, "-groups", args.groups,
            "-avalon_source_file", args.avalon_source_file]


def command(script, *arguments):
    return [sys.executable, os.path.join(SCRIPT_DIR, script), *map(str, arguments)]


def default_results_directory(root, domain, selection, timestamp=None):
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", "_".join(selection))[:72].strip("_.-") or "selection"
    stamp = timestamp or datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    return os.path.join(root, "runs", f"{domain}_{slug}_{stamp}")


def choose_results_directory(args, selection, input_func=input):
    suggested = default_results_directory(args.root, args.domain, selection)
    if not args.results_dir:
        entered = input_func(f"Results directory [{suggested}]: ").strip()
        args.results_dir = entered or suggested
    args.results_dir = os.path.abspath(os.path.expanduser(args.results_dir))
    if os.path.exists(args.results_dir):
        if not os.path.isdir(args.results_dir):
            raise ValueError(f"Results path exists and is not a directory: {args.results_dir}")
        if not args.dry_run and os.listdir(args.results_dir):
            raise ValueError(f"Results directory is not empty; choose a new path: {args.results_dir}")
    elif not args.dry_run:
        os.makedirs(args.results_dir, exist_ok=False)
    return args.results_dir


def read_csv_rows(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def get_value(row, *names):
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    return ""


def parse_int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def sum_numeric_column(rows, index):
    values = [parse_int(row[index]) for row in rows if row[index].isdigit()]
    return str(sum(values)) if values else "n/a"


def sum_ratio_column(rows, index):
    ratios = [row[index].split("/", 1) for row in rows if "/" in row[index]]
    if not ratios:
        return "n/a"
    generated = sum(parse_int(pair[0]) for pair in ratios)
    expected = sum(parse_int(pair[1]) for pair in ratios)
    return f"{generated}/{expected}"


def output_path_exists(results_dir, path):
    if not path:
        return False
    candidate = path if os.path.isabs(path) else os.path.join(results_dir, path)
    return os.path.isfile(candidate)


def load_l2p_details(results_dir):
    details = {}
    summary_paths = sorted(glob.glob(os.path.join(
        results_dir, "l2p", "**", "l2p_generation_summary_*.csv"), recursive=True))
    for path in summary_paths:
        for row in read_csv_rows(path):
            output = get_value(row, "L2P_Path", "OutputFile")
            status = get_value(row, "L2P_Generation_Status", "Status")
            if not status and output_path_exists(results_dir, output):
                status = "Generated"
            detail = {
                "id": get_value(row, "L2P_name", "MemoryID", "L2P Name"),
                "ebb": get_value(row, "EBB", "UDL EBB"),
                "fc_path": get_value(row, "FC_Path", "FCPath"),
                "status": status,
                "output": output,
                "bits": parse_int(get_value(row, "total_bits", "MappedBits")),
            }
            key = (detail["ebb"], detail["id"], detail["fc_path"], detail["output"])
            details[key] = detail

    coverage_paths = sorted(glob.glob(os.path.join(
        results_dir, "l2p", "**", "l2p_generation_check_status.csv"), recursive=True))
    for path in coverage_paths:
        for row in read_csv_rows(path):
            output = get_value(row, "OutputFile")
            detail = {
                "id": get_value(row, "MemoryID"),
                "ebb": get_value(row, "EBB"),
                "fc_path": get_value(row, "FCPath"),
                "status": "Generated" if output_path_exists(results_dir, output) else "Missing",
                "output": output,
                "bits": parse_int(get_value(row, "MappedBits")),
            }
            key = (detail["ebb"], detail["id"], detail["fc_path"], detail["output"])
            existing = details.get(key)
            if existing is None or (not existing["status"] and detail["status"]):
                details[key] = detail
    return list(details.values())


def load_timing_rows(results_dir):
    path = ebb_flow.runtime_file(results_dir, ebb_flow.TIMING_FILE)
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    if rows and rows[0] and rows[0][0].lower() == "step":
        rows = rows[1:]
    result = []
    for row in rows:
        if len(row) >= 5:
            result.append({"step": row[0], "started": row[1], "minutes": row[2],
                           "units": row[3], "status": row[4]})
    return result


def load_ebb_l2p_timing(results_dir):
    path = os.path.join(results_dir, "runtime", "l2p_by_ebb.csv")
    return {row["EBB"]: row for row in read_csv_rows(path) if row.get("EBB")}


def csv_data_rows(path, has_header=True):
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.reader(handle) if row]
    return max(0, len(rows) - (1 if has_header else 0))


def ebb_type(name):
    lowered = name.lower()
    if "prf" in lowered:
        return "PRF"
    if "psr" in lowered:
        return "PSR"
    return "Other"


def bitmap_report_rows(args, selected, details, ebb_timing):
    rows = []
    kind = BITMAP_MODES.get(args.domain, (None, None))[1]
    mapping_args = SimpleNamespace(root=args.results_dir, kind=kind)
    cma_mapping = os.path.join(args.results_dir, "udl", "cma_udl_mapping.csv")
    cma_mapping_rows = read_csv_rows(cma_mapping) if args.domain == "atom-cma" else []

    for ebb in selected:
        query_count = csv_data_rows(os.path.join(args.results_dir, "query_net", ebb, f"{ebb}_cells.csv"))
        fc_count = csv_data_rows(os.path.join(args.results_dir, "fc_extract", ebb, f"{ebb}_fc_extract.csv"))
        if args.domain == "atom-cma":
            array_rows = sum(1 for row in cma_mapping_rows if row.get("ebb") == ebb)
        else:
            mapping_files = ebb_flow.mapping_files(mapping_args, ebb)
            array_rows = sum(csv_data_rows(path) or 0 for path in mapping_files) if mapping_files else None
        udl_path = os.path.join(args.results_dir, "udl", ebb, f"{ebb}_udl_AI.csv")
        if not os.path.isfile(udl_path):
            udl_path = os.path.join(args.results_dir, "udl", ebb, "UDL_AI.csv")
        udl_count = csv_data_rows(udl_path, has_header=False)
        l2p_rows = [row for row in details if row["ebb"] == ebb]
        if l2p_rows:
            expected = len(l2p_rows)
            generated = sum(row["status"] == "Generated" for row in l2p_rows)
            files = {row["output"] for row in l2p_rows if row["output"] and output_path_exists(args.results_dir, row["output"])}
            bits = sum(row["bits"] for row in l2p_rows)
        else:
            txt_files = glob.glob(os.path.join(args.results_dir, "l2p", ebb, "*.txt"))
            expected = generated = len(txt_files) if txt_files else None
            files = set(txt_files)
            bits = None
        timing = ebb_timing.get(ebb, {})
        l2p_minutes = timing.get("minutes", "n/a")
        display = lambda value: "n/a" if value is None else str(value)
        rows.append((ebb_type(ebb), ebb, display(query_count), display(fc_count), display(array_rows),
                     display(udl_count), f"{generated}/{expected}" if expected is not None else "n/a",
                     str(len(files)) if files else "0", str(bits) if bits is not None else "n/a", l2p_minutes))
    return rows


def atom_rf_report_rows(details, results_dir):
    grouped = defaultdict(list)
    for row in details:
        if row["id"]:
            grouped[row["id"]].append(row)
    output = []
    for logical_id, rows in sorted(grouped.items()):
        generated = sum(row["status"] == "Generated" for row in rows)
        paths = {row["output"] for row in rows
             if row["output"] and output_path_exists(results_dir, row["output"])}
        bits = sum(row["bits"] for row in rows)
        output_files = ", ".join(sorted(os.path.basename(path) for path in paths))
        output.append((logical_id, f"{generated}/{len(rows)}", str(len(paths)), str(bits), output_files))
    return output


def write_run_summary(args, selected, status, failed_step=None):
    runtime_dir = os.path.join(args.results_dir, "runtime")
    os.makedirs(runtime_dir, exist_ok=True)
    path = os.path.join(runtime_dir, "run_summary.md")
    details = load_l2p_details(args.results_dir)
    timing_rows = load_timing_rows(args.results_dir)
    ebb_timing = load_ebb_l2p_timing(args.results_dir)
    selection_text = ", ".join(selected)
    lines = [
        "# L2P Run Summary",
        "",
        f"- Domain: `{args.domain}`",
        f"- Selection: `{selection_text}`",
        f"- Status: **{status}**",
        f"- Results: `{args.results_dir}`",
        f"- Collateral baseline: NVL S28C C-die only",
        f"- Bitmap folder: `{args.bitmap_dir or 'n/a'}`",
        f"- L2R folder: `{args.l2r_dir or 'n/a'}`",
    ]
    if args.dft_summary:
        lines.append(f"- DFT summary: `{args.dft_summary}`")
    if args.ram_reference:
        lines.append(f"- RAM reference: `{args.ram_reference}`")
    if args.udl_dir:
        lines.append(f"- UDL folder: `{args.udl_dir}`")
    if failed_step:
        lines.append(f"- Stopped at: `{failed_step}`")
    lines += ["", "## Step Timing", "", "| Step | Started | Minutes | EBBs/units | Status |",
              "| --- | --- | ---: | ---: | --- |"]
    total_minutes = 0.0
    for row in timing_rows:
        try:
            minutes = float(row["minutes"])
        except ValueError:
            minutes = 0.0
        total_minutes += minutes
        lines.append(f"| {row['step']} | {row['started']} | {minutes:.3f} | {row['units']} | {row['status']} |")
    if timing_rows:
        lines.append(f"| **Total** | | **{total_minutes:.3f}** | | |")
    else:
        lines.append("| No timing rows recorded | | | | |")

    if args.domain == "atom-rf":
        lines += ["", "## L2P by Array", "", "| Logical array ID | Generated/blocks | L2P files | Bits | Output file(s) |",
                  "| --- | ---: | ---: | ---: | --- |"]
        array_rows = atom_rf_report_rows(details, args.results_dir)
        if array_rows:
            lines.extend(f"| {name} | {count} | {files} | {bits} | {outputs} |"
                         for name, count, files, bits, outputs in array_rows)
            total_generated = sum(parse_int(row[1].split("/", 1)[0]) for row in array_rows)
            total_blocks = sum(parse_int(row[1].split("/", 1)[1]) for row in array_rows)
            total_files = len({name for row in array_rows for name in row[4].split(", ") if name})
            total_bits = sum(parse_int(row[3]) for row in array_rows)
            lines.append(f"| **Total** | **{total_generated}/{total_blocks}** | **{total_files}** | **{total_bits}** | |")
        else:
            lines.append("| No L2P summary rows found | | | |")
    else:
        lines += ["", "## EBB Results", "", "| Type | EBB/bitmap | Query instances | FC rows | Array-list rows | UDL rows | L2P generated/expected | L2P files | Mapped bits | L2P minutes |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        ebb_rows = bitmap_report_rows(args, selected, details, ebb_timing)
        if ebb_rows:
            lines.extend("| " + " | ".join(row) + " |" for row in ebb_rows)
            totals = [sum_numeric_column(ebb_rows, index) for index in (2, 3, 4, 5)]
            totals += [sum_ratio_column(ebb_rows, 6), sum_numeric_column(ebb_rows, 7),
                       sum_numeric_column(ebb_rows, 8),
                       f"{sum(float(row[9]) for row in ebb_rows if row[9] != 'n/a'):.3f}"]
            lines.append("|  | **Total** | " + " | ".join(f"**{value}**" for value in totals) + " |")
        else:
            lines.append("| No bitmap selections | | | | | | | | | |")
        counts = defaultdict(int)
        minutes_by_type = defaultdict(float)
        for row in ebb_rows:
            counts[row[0]] += 1
            if row[9] != "n/a":
                minutes_by_type[row[0]] += float(row[9])
        if counts:
            lines += ["", "### L2P Time by EBB Type", "", "| Type | EBBs | L2P minutes |",
                      "| --- | ---: | ---: |"]
            lines.extend(f"| {name} | {counts[name]} | {minutes_by_type[name]:.3f} |" for name in sorted(counts))

    lines += ["", "Stage timings are per run. Per-EBB L2P timing is recorded separately; PRF/PSR subtotals are grouped from selected EBB names.", ""]
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))
    print(f"Run report: {path}")
    return path


def build_plan(args, selected=None):
    if args.domain == "atom-rf":
        return [command("atom_pbist_l2p.py", "-root", args.results_dir,
                        "-array_ip", *args.array_ip,
                        "-l2r_dir", args.l2r_dir,
                        "-udl_dir", args.udl_dir or os.path.join(args.root, "udl"),
                        "-bitmap_dir", args.bitmap_dir or os.path.join(args.root, "bitmap"),
                        "-out", os.path.join(args.results_dir, "l2p"))]

    selected = selected or args.bitmaps
    common = bitmap_args(args, selected)
    query_domain = "cma" if args.domain == "atom-cma" else BITMAP_MODES[args.domain][0]
    plan = [command("ebb_query_net.py", *common, *avalon_args(args), "-domain", query_domain)]
    fc_args = [*common, *avalon_args(args), "-keyword_set", "CMA" if args.domain == "atom-cma" else "EBB"]
    if args.keyword:
        fc_args += ["-keyword", args.keyword]
    plan.append(command("ebb_fc_extract.py", *fc_args))

    if args.domain == "atom-cma":
        plan.append(command("cma_udl_derive.py", "-root", args.results_dir,
                            "-l2r_dir", args.l2r_dir, "-ebb", *selected))
        plan.append(command("cma_l2p.py", "-root", args.results_dir,
                            "-l2r_dir", args.l2r_dir, "-bitmap_dir", args.bitmap_dir,
                            "-ebb", *selected))
        return plan

    kind = BITMAP_MODES[args.domain][1]
    mapping_args = [*common, "-kind", kind,
                    "-dft_summary", args.dft_summary, "-ram_reference", args.ram_reference]
    if kind == "sram":
        mapping_args += ["-l2r_dir", args.l2r_dir]
    plan.append(command("rtl_ebb_mapping.py", *mapping_args))
    plan.append(command("fc_to_udl.py", *common))
    plan.append(command("udl_to_l2p.py", *common, "-kind", kind, "-l2r_dir", args.l2r_dir))
    return plan


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run one domain-scoped NVL L2P generation flow")
    parser.add_argument("--domain", required=True, choices=("ccf", "core", "uncore", "atom-cma", "atom-rf"))
    parser.add_argument("--root", default=PROJECT_ROOT, help="Project results root (default: NVLS28C_N2P_L2P_db/L2P_generation/L2P_generation_results)")
    parser.add_argument("--collateral-root", help="Input collateral root (default: sibling L2P_generation/input_collaterals)")
    parser.add_argument("--results-dir", help="Run output directory; if omitted, the runner prompts and suggests a unique folder")
    parser.add_argument("--bitmap-dir", help="Folder containing bitmap files for the selected domain")
    parser.add_argument("--bitmap", dest="bitmaps", nargs="+", help="Explicit bitmap/EBB names; never runs all implicitly")
    parser.add_argument("--array-ip", nargs="+", help="Atom RF logical ID, FC path, or exact FC path component")
    parser.add_argument("--l2r-dir", help="L2R collateral directory (default: selected domain's input_collaterals folder)")
    parser.add_argument("--udl-dir", help="Atom RF UDL directory (default: <root>/udl)")
    parser.add_argument("--dft-summary", help="DFT summary file (required for CCF/Core/Uncore)")
    parser.add_argument("--ram-reference", help="RAM reference CSV (required for CCF/Core/Uncore)")
    parser.add_argument("--dp", help="Avalon layout data path on the compute host")
    parser.add_argument("--maskview-host", help="Host running the active MaskView session")
    parser.add_argument("--maskview-pid", type=int, help="PID of the active MaskView process")
    parser.add_argument("--ssh-key", default=os.path.expanduser(r"~\.ssh\id_plxcag2221_Avalon"))
    parser.add_argument("--user", default=getpass.getuser())
    parser.add_argument("--groups", default="fibgroup mfa hswfafi intelall")
    parser.add_argument("--avalon-source-file", default="/p/hdk/cad/Synopsys_CadNav/latest_Avalon/Avalon.cshrc")
    parser.add_argument("--keyword", help="FC path keyword regex list; otherwise use the domain preset")
    parser.add_argument("--dry-run", action="store_true", help="Validate inputs and print commands without running them")
    return parser.parse_args(argv)


def validate_args(args):
    results_parent = os.path.dirname(os.path.abspath(args.root))
    default_collateral_root = (os.path.join(results_parent, "input_collaterals")
                               if os.path.basename(results_parent).lower() == "l2p_generation"
                               else os.path.join(results_parent, "L2P_generation", "input_collaterals"))
    collateral_root = args.collateral_root or default_collateral_root
    domain_root = os.path.join(collateral_root, COLLATERAL_DOMAINS[args.domain])
    args.bitmap_dir = args.bitmap_dir or os.path.join(domain_root, "bitmaps")
    args.l2r_dir = args.l2r_dir or os.path.join(domain_root, "l2r")
    if args.domain == "atom-rf":
        args.udl_dir = args.udl_dir or os.path.join(domain_root, "udl")
    references_root = os.path.join(collateral_root, "rtl_mapping_references")
    args.dft_summary = args.dft_summary or os.path.join(references_root, DFT_SUMMARY_NAME)
    args.ram_reference = args.ram_reference or os.path.join(references_root, RAM_REFERENCE_NAME)

    if args.domain == "atom-rf":
        if not args.array_ip:
            raise ValueError("Atom RF requires --array-ip with one or more exact IP selectors.")
        if not os.path.isdir(args.bitmap_dir) or not os.path.isdir(args.udl_dir):
            raise ValueError("Atom RF bitmap and UDL directories must exist.")
        if not os.path.isdir(args.l2r_dir):
            raise ValueError(f"L2R directory not found: {args.l2r_dir}")
        groups = atom_pbist_l2p.load_udl_groups(args.root, args.udl_dir)
        matched = {gid for gid, instances in groups.items()
                   if any(atom_pbist_l2p.matches_array_ip(selector, gid, instance[0])
                          for selector in args.array_ip for instance in instances)}
        if not matched:
            raise ValueError(f"No Atom RF UDL entries match the selected array IP(s): {', '.join(args.array_ip)}")
        return None

    if not args.bitmap_dir or not os.path.isdir(args.bitmap_dir):
        raise ValueError("A valid --bitmap-dir is required for bitmap-scoped domains.")
    if not args.bitmaps:
        raise ValueError("Provide one or more explicit --bitmap names.")
    selected = resolve_bitmaps(args.bitmap_dir, args.domain, args.bitmaps)
    if not os.path.isdir(args.l2r_dir):
        raise ValueError(f"L2R directory not found: {args.l2r_dir}")
    if args.domain in BITMAP_MODES:
        for label, path in (("DFT summary", args.dft_summary), ("RAM reference", args.ram_reference)):
            if not path or not os.path.isfile(path):
                raise ValueError(f"A valid {label} path is required.")
        if not args.dp or not args.maskview_host or not args.maskview_pid:
            raise ValueError("Bitmap query/extract requires --dp, --maskview-host, and --maskview-pid.")
    if args.domain == "atom-cma" and (not args.dp or not args.maskview_host or not args.maskview_pid):
        raise ValueError("Atom CMA query/extract requires --dp, --maskview-host, and --maskview-pid.")
    return selected


def run(args):
    selected = validate_args(args)
    selection = selected if selected is not None else args.array_ip
    choose_results_directory(args, selection)

    print("Current collateral baseline: NVL S28C C-die only; verify all inputs for any other design.")
    print(f"Results directory: {args.results_dir}")
    plan = build_plan(args, selected)
    run_status = "completed"
    failed_step = None
    return_code = 0
    for index, argv in enumerate(plan):
        if args.dry_run:
            print(shlex.join(argv))
            continue
        if os.path.basename(argv[1]) == "ebb_fc_extract.py" and not args.keyword:
            prompt = "FC keyword(s) (comma-separated; Enter uses the domain preset): "
            keyword = input(prompt).strip()
            if keyword:
                argv.extend(["-keyword", keyword])
        print(f"Running {os.path.basename(argv[1])} ({index + 1}/{len(plan)})")
        result = subprocess.run(argv, check=False)
        if result.returncode:
            print(f"Stopped: {os.path.basename(argv[1])} exited with status {result.returncode}.", file=sys.stderr)
            run_status = "failed"
            failed_step = f"{os.path.basename(argv[1])} (exit {result.returncode})"
            return_code = result.returncode
            break
    if not args.dry_run:
        try:
            write_run_summary(args, selection, run_status, failed_step)
        except OSError as error:
            print(f"WARNING: could not write runtime/run_summary.md: {error}", file=sys.stderr)
    return return_code


def main(argv=None):
    args = parse_args(argv)
    try:
        return run(args)
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())