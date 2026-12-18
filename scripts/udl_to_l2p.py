#!/usr/bin/env python3
"""Step 5 of the EBB flow: L2P files for each EBB from its UDL, the bitmap, and the L2R CSVs.

Reads <root>/udl/<EBB>/<EBB>_udl_AI.csv, the bitmaps in -bitmap_path, and <root>/l2r (or <root>/l2r/<EBB> when it exists),
and writes <root>/l2p/<EBB>/ with a summary_and_log folder. Runs generate_l2p.py.
"""

import argparse
import csv
import glob
import os
import sys
import time
from collections import Counter

import ebb_flow as flow


def parse_args():
    parser = argparse.ArgumentParser(description="L2P per EBB")
    flow.add_flow_args(parser)
    parser.add_argument("-kind", choices=("ccf", "uncore", "sram"), required=True,
                        help="ccf matches physical paths through the RTL map; uncore matches the WBP/MEM tokens of the UDL ID")
    parser.add_argument("-bitmapextension", default="bitmap", help="Bitmap file extension")
    parser.add_argument("-l2r_dir", help="L2R folder (default: <root>/l2r, or <root>/l2r/<EBB> when present)")
    parser.add_argument("-sort_rows", action="store_true", help="ccf only: write each instance in Bank,Row,Col,Bit order")
    return parser.parse_args()


def latest_summary(folder):
    files = sorted(glob.glob(os.path.join(folder, "summary_and_log", "l2p_generation_summary_*.csv")))
    return files[-1] if files else None


@flow.timed("l2p")
def main():
    args = flow.resolve_flow(parse_args())
    l2r_root = args.l2r_dir or flow.folder(args, "l2r")
    if not any(True for _ in os.scandir(l2r_root)):
        flow.next_step("provide the L2R CSVs", [f"{l2r_root} is empty. Copy the L2R CSVs (Bank,Row,Col,Bit,SchematicPath) there, then rerun."])
        sys.exit(2)
    results, failed = [], False
    for ebb in args.ebbs:
        ebb_started = time.perf_counter()
        started = time.strftime("%Y-%m-%d %H:%M:%S")
        udl_candidates = [
            os.path.join(flow.folder(args, "udl"), ebb, f"{ebb}_udl_AI.csv"),
            os.path.join(flow.folder(args, "udl"), ebb, "UDL_AI.csv"),
        ]
        udl = next((path for path in udl_candidates if os.path.isfile(path)), None)
        if udl is None:
            print(f"{ebb}: no UDL at {udl_candidates[0]}; run fc-to-udl first")
            failed = True
            flow.record_ebb_l2p_timing(args.root, ebb, started, time.perf_counter() - ebb_started,
                                       "failed", 0, 0, 0, 0)
            continue
        per_ebb = os.path.join(l2r_root, ebb)
        command = ["-udl", udl, "-bitmap_dir", args.bitmap_path, "-l2r_dir", per_ebb if os.path.isdir(per_ebb) else l2r_root,
                   "-o", os.path.join(flow.folder(args, "l2p"), ebb), "-bitmapextension", args.bitmapextension]
        if args.kind in ("ccf", "sram"):
            maps = flow.mapping_files(args, ebb)
            if len(maps) != 1:
                print(f"{ebb}: ccf needs one RTL mapping in {flow.mapping_root(args)}")
                failed = True
                flow.record_ebb_l2p_timing(args.root, ebb, started, time.perf_counter() - ebb_started,
                                           "failed", 0, 0, 0, 0)
                continue
            command += ["-rtl_map", maps[0]]
            if args.kind == "sram":
                command.append("-sram")
            else:
                command.append("-suffix=")
            if args.sort_rows:
                command.append("-sort_rows")
        code = flow.run_script("generate_l2p.py", command)
        out_dir = os.path.join(flow.folder(args, "l2p"), ebb)
        summary = latest_summary(out_dir)
        txt_files = sorted(glob.glob(os.path.join(out_dir, "*.txt")))
        status = Counter()
        summary_rows = []
        if summary:
            with open(summary, encoding="utf-8-sig", newline="") as handle:
            summary_rows = list(csv.DictReader(handle))
            status = Counter(row["L2P_Generation_Status"] for row in summary_rows)
        elif txt_files:
            for path in txt_files:
                with open(path, encoding="utf-8-sig") as source:
                    has_data = any(line.strip() and not line.startswith("#")
                                   and line.strip() != "Bank,Row,Col,Bit,FC_X,FC_Y" for line in source)
                status["Generated" if has_data else "Failed"] += 1
        coverage_path = os.path.join(out_dir, "l2p_generation_check_status.csv")
        coverage_rows = []
        if os.path.isfile(coverage_path):
            with open(coverage_path, encoding="utf-8-sig", newline="") as handle:
                coverage_rows = list(csv.DictReader(handle))
        mapped_bits = sum(int(float(row.get("total_bits", row.get("MappedBits", 0)) or 0))
                          for row in summary_rows or coverage_rows)
        expected = len(summary_rows or coverage_rows) or sum(status.values())
        generated = status.get("Generated", 0)
        ebb_failed = bool(code) or (not summary and not txt_files) or set(status) - {"Generated"}
        failed = failed or ebb_failed
        flow.record_ebb_l2p_timing(
            args.root, ebb, started, time.perf_counter() - ebb_started,
            "failed" if ebb_failed else "ok", expected, generated, len(txt_files), mapped_bits)
        results.append((ebb, dict(status)))

    print()
    for ebb, status in results:
        print(f"{ebb:<48}{status or 'no summary'}")
    if failed:
        flow.next_step("review the L2P results", [
            "Any status other than Generated needs review: see l2p/<EBB>/summary_and_log/l2p_generation_summary_*.csv and the log.",
            "For uncore, a Failed row with 0 bits usually means l2r held another EBB's file; use l2r/<EBB>/ for each EBB."])
        sys.exit(1)
    flow.next_step("check the L2P results", [
        f"All EBBs generated under {flow.folder(args, 'l2p')}.",
        "Review any EBB that is not fully Generated, then hand the l2p/<EBB> folders over."])


if __name__ == "__main__":
    main()
