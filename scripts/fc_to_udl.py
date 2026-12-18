#!/usr/bin/env python3
"""Step 4 of the EBB flow: UDL for each EBB from its RTL array list and FC extract.

Reads <root>/rtl_to_ebb_array_list/<EBB>/*_rtl_path.csv and <root>/fc_extract/<EBB>/<EBB>_fc_extract.csv and writes
<root>/udl/<EBB>/<EBB>_udl_AI.csv (with the EBB mapping table and log). Runs generate_udl.py.
SRAM array lists are read directly from <root>/rtl_to_ebb_array_list; CCF/Uncore array lists are in per-EBB subfolders.
"""

import argparse
import csv
import glob
import os
import sys

import ebb_flow as flow


def parse_args():
    parser = argparse.ArgumentParser(description="UDL per EBB")
    flow.add_flow_args(parser)
    parser.add_argument("-L2PFF", default="BP_WBP_MEM", help="Array list columns combined into the L2P memory ID")
    parser.add_argument("-RTL_Header", default="RTL")
    parser.add_argument("-EBB_Header", default="EBB")
    return parser.parse_args()


def count_rows(path, header):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return sum(1 for row in csv.reader(handle) if row) - (1 if header else 0)


@flow.timed("udl")
def main():
    args = flow.resolve_flow(parse_args())
    results, failed = [], False
    for ebb in args.ebbs:
        maps = flow.mapping_files(args, ebb)
        fc = os.path.join(flow.folder(args, "fc_extract"), ebb, f"{ebb}_fc_extract.csv")
        if len(maps) != 1 or not os.path.isfile(fc):
            print(f"{ebb}: need exactly one RTL mapping in {flow.mapping_root(args)} and the FC extract; skipping")
            failed = True
            continue
        out = os.path.join(flow.folder(args, "udl"), ebb)
        udl_name = f"{ebb}_udl_AI.csv"
        code = flow.run_script("generate_udl.py", ["-AL", maps[0], "-FCEBBL", fc, "-filename", udl_name, "-out", out,
                                                   "-L2PFF", args.L2PFF, "-RTL_Header", args.RTL_Header, "-EBB_Header", args.EBB_Header])
        udl = os.path.join(out, udl_name)
        expected = count_rows(maps[0], True)
        written = count_rows(udl, False) if os.path.isfile(udl) else 0
        failed = failed or bool(code) or written != expected
        results.append((ebb, expected, written))

    print()
    print(f"{'EBB':<48}{'array list rows':>16}{'UDL rows':>10}  status")
    for ebb, expected, written in results:
        print(f"{ebb:<48}{expected:>16}{written:>10}  {'OK' if expected == written else 'UNMATCHED ROWS: see udl/<EBB>/UDL_Generation.log'}")
    if failed:
        flow.next_step("fix the UDL before generating L2P", [
            "Each array list row must match one FC extract row. Check udl/<EBB>/UDL_Generation.log for 'No match found'."])
        sys.exit(1)
    l2r = flow.folder(args, "l2r")
    has_l2r = any(True for _ in os.scandir(l2r))
    lines = [f"L2R CSVs ({'found' if has_l2r else 'NOT FOUND'}) must be in {l2r} with columns Bank,Row,Col,Bit,SchematicPath."]
    if not has_l2r:
        lines.append("Copy the L2R files there first. For uncore, put each EBB's own L2R files in l2r/<EBB>/ so only they are matched.")
    lines.append(f"{flow.script_command('udl_to_l2p.py')} -bitmap_path {args.bitmap_path} -kind <ccf|uncore> -ebb {' '.join(args.ebbs)}")
    flow.next_step("run udl-to-l2p (L2P per EBB)", lines)


if __name__ == "__main__":
    main()
