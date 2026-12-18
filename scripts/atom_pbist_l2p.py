#!/usr/bin/env python3
"""Standalone Atom (PBIST) L2P generation.

Atom memories are PBIST: each logical memory (UDL ID m<module>c<core>_<unit>_<array>,
or m<module>_l2_c6 for the module-level L2 C6) is one output file that concatenates
every physical EBB instance of that memory. The L2R CSVs are per-core (per-module for
c6) templates whose RTL SIGNAL paths select the EBB instance (cluster token) and the
bitmap cell (ordered bracket indices of the path tail), matching the FLASH tool output
(reference: arw_frf128_l2p).

Reads  <root>/udl/<EBB>/<EBB>_udl_AI.csv, <root>/bitmap, <root>/l2r
Writes <root>/l2p/<family>/<ID>.txt and <root>/l2p/summary_and_log/
"""

import argparse
import csv
import glob
import os
import re
import sys
import time
from collections import OrderedDict

from atom_data import default_atom_collateral_root, default_atom_root

ROOT = default_atom_root("atom_rf")
COLLATERAL_ROOT = default_atom_collateral_root("atom_rf")

# Family = last token of the UDL ID. l2r files are matched in the given order;
# inst is the regex that cuts the RTL SIGNAL into (cluster token, tail).
FAMILIES = {
    "ariqm":  dict(l2r=["iqm.csv"],                            inst=r"/(ariqminst\[\d+\]/ariqm[a-z])/(.*)$"),
    "prf0":   dict(l2r=["prf0.csv"],                           inst=r"/(exprfexmem\d+)/(.*)$"),
    "prf2":   dict(l2r=["prf2.csv"],                           inst=r"/(exprfagmem\d+)/(.*)$"),
    "frfpd":  dict(l2r=["frf.csv"],                            inst=r"/(frfpmem\d+qw\d+)/(.*)$"),
    "dcdata": dict(l2r=["dcdata.csv"],                         inst=r"/(dcdata\[\d+\])/(.*)$"),
    "dcfill": dict(l2r=["dcfill.csv"],                         inst=r"/(dcfill\[\d+\])/(.*)$"),
    "dcstd":  dict(l2r=["dcstdhi.csv", "dcstdlo.csv"],         inst=r"/(dcstd\[\d+\])/(.*)$"),
    "c6":     dict(l2r=["abinazmi_c6.csv", "abinazmi_c6_ecc.csv"], inst=r"/(mem\[\d+\])/(.*)$"),
}

BITMAPS = {
    "arsplitiq": "arsplitiq.csv",
    "exprfmem0": "exprfmem0_raster.csv",
    "exprfmem1": "exprfmem1_raster.csv",
    "exprfmem2": "exprfmem2_raster.csv",
    "frfpmem128": "frfpmem128_raster.csv",
    "frfpmem96": "frfpmem96_raster.csv",
    "l2c6": "l2c6_bitmap.csv",
    "dcdata": "dcdata_raster.csv",
    "dcfill": "dcfill_raster.csv",
    "dcstd": "dcstd_raster.csv",
}

SEG_RE = re.compile(r"[./]")
IDX_RE = re.compile(r"\[(\d+)\]")
NAME_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)")


def format_coord(val):
    """Intel L2P coordinate format: at least 1 decimal, up to 3, trailing zeros trimmed."""
    s = f"{round(val, 3):.3f}".rstrip("0")
    if s.endswith("."):
        s += "0"
    return s


def parse_key(text):
    """(names of all segments, flat index tuple) for a path/key."""
    names, idx = [], []
    for seg in SEG_RE.split(text):
        if not seg:
            continue
        m = NAME_RE.match(seg)
        names.append(m.group(1) if m else seg)
        idx.extend(int(i) for i in IDX_RE.findall(seg))
    return tuple(names), tuple(idx)


def is_subsequence(needle, haystack):
    it = iter(haystack)
    return all(name in it for name in needle)


def load_bitmap(path):
    """{names tuple: {idx tuple: (x, y)}} plus the identifier of the first key."""
    groups = {}
    bm_id = ""
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        for row in reader:
            if not row or not row[0].strip():
                continue
            key, x, y = row[0].strip(), float(row[2]), float(row[3])
            names, idx = parse_key(key)
            cells = groups.setdefault(names, {})
            if idx in cells:
                raise ValueError(f"{os.path.basename(path)}: duplicate bitmap cell {key}")
            cells[idx] = (x, y)
            if not bm_id:
                bm_id = ".".join(names)
    return groups, bm_id


def bitmap_group(groups, tail_names):
    """Bitmap name group whose name sequence appears in the L2R tail (single group as fallback)."""
    candidates = [names for names in groups if is_subsequence(names, tail_names)]
    if len(candidates) == 1:
        return groups[candidates[0]]
    if not candidates and len(groups) == 1:
        return next(iter(groups.values()))
    return None


def load_l2r(path, inst_re):
    """Header columns and clusters: OrderedDict cluster -> list of (logical cols, tail)."""
    clusters = OrderedDict()
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        header = [h.lstrip("#").strip() for h in header[:-1]]
        for row in reader:
            if not row or len(row) < 2:
                continue
            signal = row[-1].strip()
            m = inst_re.search(signal)
            if not m:
                raise ValueError(f"{os.path.basename(path)}: no instance token in {signal}")
            clusters.setdefault(m.group(1), []).append((row[:-1], m.group(2)))
    return header, clusters


def transform(orientation, x0, y0, bm_x, bm_y):
    if orientation == "ROT_180_REF_X":
        return x0 - bm_x, y0 + bm_y
    if orientation == "ROT_0_REF_0":
        return x0 + bm_x, y0 + bm_y
    if orientation == "ROT_180_REF_0":
        return x0 - bm_x, y0 - bm_y
    if orientation == "ROT_0_REF_X":
        return x0 + bm_x, y0 - bm_y
    return x0 + bm_x, y0 + bm_y


def canon(text):
    return re.sub(r"[./]", "", text)


def load_udl_groups(root, udl_dir=None):
    """UDL rows grouped by ID: {id: [(fc_path, ebb, x0, y0, orientation), ...]}."""
    groups = {}
    udl_dir = udl_dir or os.path.join(root, "udl")
    for path in sorted(glob.glob(os.path.join(udl_dir, "*", "*_udl_AI.csv"))):
        with open(path, encoding="utf-8-sig", newline="") as handle:
            for row in csv.reader(handle):
                if not row or not row[0].strip():
                    continue
                groups.setdefault(row[0].strip(), []).append(
                    (row[1].strip(), row[2].strip(), float(row[3]), float(row[4]), row[5].strip()))
    return groups


def matches_array_ip(selector, gid, fc_path):
    selector = selector.replace("\\", "/").strip("/")
    path = fc_path.replace("\\", "/").strip("/")
    if selector == gid or selector == path or path.endswith("/" + selector):
        return True
    return selector in path.split("/")


def main():
    parser = argparse.ArgumentParser(description="Atom PBIST L2P generation")
    parser.add_argument("-root", default=ROOT, help=f"Atom flow root (default: {ROOT})")
    parser.add_argument("-family", nargs="*", choices=sorted(FAMILIES), help="Memory families to generate (default: all)")
    parser.add_argument("-array_ip", nargs="+", help="Exact logical ID, FC path, or FC path component to generate")
    parser.add_argument("-l2r_dir", help="L2R directory (default: <root>/l2r)")
    parser.add_argument("-udl_dir", help="UDL directory (default: <root>/udl)")
    parser.add_argument("-bitmap_dir", help="Bitmap directory (default: <root>/bitmap)")
    parser.add_argument("-out", help="Output folder (default: <root>/l2p)")
    args = parser.parse_args()

    start = time.time()
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    root = args.root
    out_root = args.out or os.path.join(root, "l2p")
    input_root = COLLATERAL_ROOT if os.path.abspath(root) == os.path.abspath(ROOT) else root
    bitmap_dir = args.bitmap_dir or os.path.join(input_root, "bitmaps")
    if not os.path.isdir(bitmap_dir):
        bitmap_dir = args.bitmap_dir or os.path.join(input_root, "bitmap")
    l2r_dir = args.l2r_dir or os.path.join(input_root, "l2r")
    udl_dir = args.udl_dir or os.path.join(input_root, "udl")

    udl_groups = load_udl_groups(root, udl_dir)
    selected_ids = None
    if args.array_ip:
        selected_ids = {
            gid for gid, instances in udl_groups.items()
            if any(matches_array_ip(selector, gid, instance[0])
                   for selector in args.array_ip for instance in instances)
        }
        if not selected_ids:
            raise SystemExit(f"No Atom RF UDL IDs match array IP selection: {', '.join(args.array_ip)}")
    families = args.family or (sorted({gid.rsplit("_", 1)[-1] for gid in selected_ids})
                               if selected_ids is not None else list(FAMILIES))
    if selected_ids is not None:
        family_ids = {gid for gid in selected_ids if gid.rsplit("_", 1)[-1] in families}
        if not family_ids:
            raise SystemExit("The selected array IP does not match the requested family")
        selected_ids = family_ids
    bitmap_cache = {}
    summary_rows = []
    failed = False

    for family in families:
        config = FAMILIES[family]
        inst_re = re.compile(config["inst"])
        l2r_data = []  # (filename, header, clusters)
        for fname in config["l2r"]:
            header, clusters = load_l2r(os.path.join(l2r_dir, fname), inst_re)
            l2r_data.append((fname, header, clusters))

        ids = sorted(gid for gid in udl_groups
                 if gid.split("_")[-1] == family and (selected_ids is None or gid in selected_ids))
        if not ids:
            print(f"{family}: no UDL IDs found; skipping")
            failed = True
            continue
        out_dir = os.path.join(out_root, family)
        os.makedirs(out_dir, exist_ok=True)

        for gid in ids:
            instances = udl_groups[gid]
            blocks = []
            total_bits = 0
            for fname, header, clusters in l2r_data:
                for cluster, rows in clusters.items():
                    cluster_canon = canon(cluster)
                    match = [inst for inst in instances if canon(inst[0]).endswith(cluster_canon)]
                    if len(match) != 1:
                        print(f"{gid}: {len(match)} UDL instances match L2R cluster {cluster} in {fname}")
                        failed = True
                        continue
                    fc_path, ebb, x0, y0, orientation = match[0]
                    if ebb not in bitmap_cache:
                        bitmap_cache[ebb] = load_bitmap(os.path.join(bitmap_dir, BITMAPS[ebb]))
                    groups, bm_id = bitmap_cache[ebb]

                    lines, missing = [], 0
                    tail_names = None
                    group_cache = {}
                    for logical, tail in rows:
                        names, idx = parse_key(tail)
                        if tail_names is None:
                            tail_names = "/".join(names)
                        if names not in group_cache:
                            group_cache[names] = bitmap_group(groups, names)
                        cells = group_cache[names]
                        cell = cells.get(idx) if cells else None
                        if cell is None:
                            missing += 1
                            continue
                        fc_x, fc_y = transform(orientation, x0, y0, cell[0], cell[1])
                        lines.append(",".join(logical) + f",{format_coord(fc_x)},{format_coord(fc_y)}")
                    if missing:
                        print(f"{gid}: {missing}/{len(rows)} unmapped L2R rows for {cluster} ({ebb})")
                        failed = True
                    status = "Generated" if lines and not missing else "Failed"
                    total_bits += len(lines)
                    blocks.append({
                        "id": gid, "bits": len(lines), "orientation": orientation, "ebb": ebb,
                        "l2r": fname, "bitmap": BITMAPS[ebb], "fc_path": fc_path,
                        "l2r_id": f"{cluster} & {tail_names}", "bm_id": bm_id,
                        "header": ",".join(header), "lines": lines, "status": status,
                    })

            out_file = os.path.join(out_dir, f"{gid}.txt")
            with open(out_file, "w", encoding="utf-8", newline="\n") as handle:
                for pos, block in enumerate(blocks):
                    if pos:
                        handle.write("\n")
                    handle.write(f"# {block['id']}\n")
                    handle.write(f"# Total bits                  : {block['bits']}\n")
                    handle.write(f"# Rotation                    : {block['orientation']}\n")
                    handle.write(f"# EBB Name                    : {block['ebb']}\n")
                    handle.write(f"# L2R file(s)                 : {block['l2r']}\n")
                    handle.write(f"# Bitmap file(s)              : {block['bitmap']}\n")
                    handle.write(f"# FC Path                     : {block['fc_path']}\n")
                    handle.write(f"# L2R Identifier(s)   1       : {block['l2r_id']}\n")
                    handle.write(f"# Bitmap Identifier(s)        : {block['bm_id']}\n")
                    handle.write("\n")
                    handle.write(f"#{block['header']},FC_X,FC_Y\n")
                    for line in block["lines"]:
                        handle.write(line + "\n")
            print(f"{gid:<24} {len(blocks):3} instance(s)  {total_bits:7} bits -> {out_file}")
            for block in blocks:
                summary_rows.append([
                    block["id"], block["status"], out_file, block["bits"], block["fc_path"],
                    f'"{block["l2r_id"]}"', f'"{block["bm_id"]}"', block["ebb"],
                    f'"{block["bitmap"]}"', f'"{block["l2r"]}"', f'"{bitmap_dir}"', f'"{l2r_dir}"'])

    log_dir = os.path.join(out_root, "summary_and_log")
    os.makedirs(log_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    summary_path = os.path.join(log_dir, f"l2p_generation_summary_{stamp}.csv")
    with open(summary_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["L2P_name", "L2P_Generation_Status", "L2P_Path", "total_bits", "FC_Path",
                         "L2R_Inst_name_Matched", "Bitmap_inst_name_matched", "UDL EBB",
                         "Bitmap_filename", "L2R_filename", "Bitmap_dir", "L2R_dir"])
        writer.writerows(summary_rows)
    print(f"\nSummary: {summary_path}")

    minutes = (time.time() - start) / 60
    runtime_dir = os.path.join(root, "runtime")
    os.makedirs(runtime_dir, exist_ok=True)
    with open(os.path.join(runtime_dir, "flow_timing.csv"), "a", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerow(["l2p", started, f"{minutes:.3f}", len(families), "fail" if failed else "ok"])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
