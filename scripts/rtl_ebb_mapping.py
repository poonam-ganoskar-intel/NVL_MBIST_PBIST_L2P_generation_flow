#!/usr/bin/env python3
"""Step 3 of the EBB flow: RTL-to-EBB array list for each EBB, from its FC extract and the DFT/RAM references.

Reads <root>/fc_extract/<EBB>/<EBB>_fc_extract.csv and writes <root>/rtl_to_ebb_array_list/<EBB>/<EBB>_<kind>_rtl_path.csv
plus a per-EBB status row and a combined status report. Runs generate_rtl_paths.py.
SRAM output files are flat under <root>/rtl_to_ebb_array_list; CCF/Uncore files are grouped by EBB beneath it.
"""

import argparse
import csv
import os
import shutil
import sys
import tempfile

import ebb_flow as flow


def parse_args():
    parser = argparse.ArgumentParser(description="RTL-to-EBB array list per EBB")
    flow.add_flow_args(parser)
    parser.add_argument("-kind", choices=("ccf", "uncore", "sram"), required=True,
                        help="Mapping rules; sram requires L2R physical-instance evidence")
    parser.add_argument("-l2r_dir", help="SRAM L2R folder (default: <root>/l2r)")
    parser.add_argument("-dft_summary", help="DFT summary (default: *.dftSummary in the flow root)")
    parser.add_argument("-ram_reference", help="RAM reference CSV (default: *ram_list*.csv in the flow root)")
    return parser.parse_args()


@flow.timed("rtl_to_ebb_array_list")
def main():
    args = flow.resolve_flow(parse_args())
    refs = flow.find_references(args.root, args.dft_summary, args.ram_reference)
    missing = [label for label, path in refs.items() if not path]
    if missing:
        flow.next_step("provide the references", [f"Missing: {', '.join(missing)}. Copy them into {args.root} "
                                                  "or pass -dft_summary / -ram_reference, then rerun this step."])
        sys.exit(2)
    fc_files = [os.path.join(flow.folder(args, "fc_extract"), ebb, f"{ebb}_fc_extract.csv") for ebb in args.ebbs]
    absent = [path for path in fc_files if not os.path.isfile(path)]
    if absent:
        flow.next_step("run ebb-fc-extract first", [f"No FC extract for: {', '.join(os.path.basename(p) for p in absent)}"])
        sys.exit(2)

    out_root = flow.mapping_root(args)
    flat = args.kind == "sram"
    os.makedirs(out_root, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rtl_map_") as work:
        listed, other = os.path.join(work, "listed.txt"), os.path.join(work, "empty.txt")
        with open(listed, "w", encoding="utf-8") as handle:
            handle.write("".join(f"{ebb}\n" for ebb in args.ebbs))
        open(other, "w", encoding="utf-8").close()
        staging = os.path.join(work, "out")
        kind_flag = ["--kind", args.kind]
        if args.kind == "sram":
            kind_flag += ["--l2r-dir", args.l2r_dir or flow.folder(args, "l2r")]
        code = flow.run_script("generate_rtl_paths.py", [
            "--root", args.root, *kind_flag,
            "--ccf-bitmap", listed if args.kind == "ccf" else other,
            "--uncore-bitmap", listed if args.kind in ("uncore", "sram") else other, "--fc-file", *fc_files,
            "--dft-summary", refs["DFT summary"], "--ram-reference", refs["RAM reference CSV"], "--output-dir", staging])
        report_path = os.path.join(staging, "rtl_to_ebb_mapping_by_bitmap_status.csv")
        rows = []
        if os.path.isfile(report_path):
            with open(report_path, encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            shutil.copyfile(report_path, os.path.join(out_root, "rtl_to_ebb_mapping_by_bitmap_status.csv"))
        for row in rows:
            target = out_root if flat else os.path.join(out_root, row["EBB"])
            os.makedirs(target, exist_ok=True)
            produced = os.path.join(staging, row["OutputFile"])
            if os.path.isfile(produced) and row["UnresolvedRTLToFCPaths"] == "0":
                shutil.copyfile(produced, os.path.join(target, row["OutputFile"]))
            with open(os.path.join(target, f"{row['EBB']}_rtl_mapping_status.csv"), "w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)

    print()
    print(f"{'EBB':<48}{'FC rows':>8}{'RTL paths':>10}{'unresolved':>11}  status")
    for row in rows:
        print(f"{row['EBB']:<48}{row['FCExtractRows']:>8}{row['RTLPathEntries']:>10}{row['UnresolvedRTLToFCPaths']:>11}  {row['MissingData'][:60]}")
    if code or not rows:
        flow.next_step("fix the unresolved RTL paths", [
            f"Open the *_rtl_mapping_status.csv reports under {out_root} and the output above.",
            "An unresolved FC path usually means the FC extract keyword cut the path at the wrong instance or the RAM reference lacks that RAM.",
            "Do not continue to the UDL until every EBB reports 0 unresolved."])
        sys.exit(code or 1)
    flow.next_step("run fc-to-udl (UDL per EBB)", [
        f"{flow.script_command('fc_to_udl.py')} -bitmap_path {args.bitmap_path} -ebb {' '.join(args.ebbs)}"])


if __name__ == "__main__":
    main()
