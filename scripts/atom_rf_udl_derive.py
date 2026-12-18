#!/usr/bin/env python3
"""Derive Atom RF UDLs from validated full-chip placement extracts."""

import argparse
import csv
import math
import os
import re
from collections import defaultdict


MODULES = {("0", "asl"): 0, ("0", "asr"): 1, ("1", "asl"): 2, ("1", "asr"): 3}
CONTEXT = re.compile(r"/sfc_atomslice(\d+)/par_(asl|asr)/atom[lr]_wrap/atom[lr]/(c\d+|bus)/(.+)$")
ORIENTATIONS = {"ROT_0_REF_0", "ROT_0_REF_X", "ROT_180_REF_0", "ROT_180_REF_X"}
EBBS = ("arsplitiq", "dcdata", "dcfill", "dcstd", "exprfmem0", "exprfmem1",
        "exprfmem2", "frfpmem128", "frfpmem96", "l2c6")


def logical_id(ebb, path):
    match = CONTEXT.search(path)
    if not match or (match[1], match[2]) not in MODULES:
        raise ValueError(f"Unrecognized Atom RF placement context: {path}")
    module = MODULES[(match[1], match[2])]
    core, tail = match[3], match[4]
    if ebb == "l2c6" and core == "bus" and re.fullmatch(r"infrp/infr/l2c6_top/l2c6submarray\.l2c6mem\.ebb\.mem\[\d+\]", tail):
        return f"m{module}_l2_c6"
    if not re.fullmatch(r"c\d+", core):
        raise ValueError(f"Unexpected Atom RF core context for {ebb}: {path}")
    family = None
    if ebb == "arsplitiq" and re.fullmatch(r"arrp/arr/ariqminst\[\d+\]ariqm[a-z]", tail):
        family = "arr_ariqm"
    elif ebb in {"dcdata", "dcfill", "dcstd"} and re.fullmatch(rf"mectp/mect/{ebb}\[\d+\]", tail):
        family = f"mec_{ebb}"
    elif ebb in {"exprfmem0", "exprfmem1", "exprfmem2"}:
        index = ebb[-1]
        if tail == f"arrp/arr/exprfexmem{index}":
            family = "iec_prf0"
        elif tail == f"arrp/arr/exprfagmem{index}":
            family = "iec_prf2"
    elif ebb in {"frfpmem128", "frfpmem96"} and re.fullmatch(r"fpap/fpa/frfpmem\d+qw\d+", tail):
        family = "fpc_frfpd"
    if family is None:
        raise ValueError(f"Unrecognized Atom RF instance for {ebb}: {path}")
    return f"m{module}{core}_{family}"


def derive(fc_dir, output_dir, ebbs):
    if os.path.exists(output_dir) and (not os.path.isdir(output_dir) or os.listdir(output_dir)):
        raise ValueError(f"UDL output directory must be new or empty: {output_dir}")
    rows_by_ebb = defaultdict(list)
    seen = set()
    fields = {"FC EBB Path", "EBB", "ORIGIN_FC-X", "ORIGIN_FC-Y", "ORIENTATION"}
    for ebb in ebbs:
        path = os.path.join(fc_dir, ebb, f"{ebb}_fc_extract.csv")
        with open(path, encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not fields.issubset(reader.fieldnames or []):
                raise ValueError(f"Missing FC extract columns: {path}")
            for row in reader:
                fc_path = row["FC EBB Path"].strip()
                orientation = row["ORIENTATION"].strip()
                x, y = row["ORIGIN_FC-X"].strip(), row["ORIGIN_FC-Y"].strip()
                if row["EBB"].strip() != ebb or not fc_path or fc_path in seen:
                    raise ValueError(f"Invalid or duplicate FC instance in {path}: {fc_path}")
                if orientation not in ORIENTATIONS or not all(math.isfinite(float(value)) for value in (x, y)):
                    raise ValueError(f"Invalid placement for {fc_path}")
                seen.add(fc_path)
                rows_by_ebb[ebb].append([logical_id(ebb, fc_path), fc_path, ebb, x, y, orientation])
        if not rows_by_ebb[ebb]:
            raise ValueError(f"Empty FC extract: {path}")
    for ebb, rows in sorted(rows_by_ebb.items()):
        folder = os.path.join(output_dir, ebb)
        os.makedirs(folder, exist_ok=False)
        with open(os.path.join(folder, f"{ebb}_udl_AI.csv"), "w", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerows(sorted(rows))
    print(f"Derived {sum(map(len, rows_by_ebb.values()))} UDL rows across {len(rows_by_ebb)} EBBs in {output_dir}")


def main():
    parser = argparse.ArgumentParser(description="Derive Atom RF UDLs from existing FC extracts")
    parser.add_argument("--fc-dir", required=True, help="Directory containing per-EBB FC extract folders")
    parser.add_argument("--output-dir", required=True, help="New or empty UDL output directory")
    parser.add_argument("--ebb", nargs="+", choices=EBBS, default=EBBS)
    args = parser.parse_args()
    derive(args.fc_dir, args.output_dir, args.ebb)


if __name__ == "__main__":
    main()