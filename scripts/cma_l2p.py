#!/usr/bin/env python3
"""Atom CMA (PBIST) L2P generation from the derived UDL mapping.

Reads udl/cma_udl_mapping.csv (produced by cma_udl_derive.py), the per-EBB UDLs,
the bitmaps in input_collaterals/atom_cma/bitmaps, and the L2R templates in input_collaterals/atom_cma/l2r.
Each L2R template cluster expands to one output block per matched module/core
instance; blocks are appended per UDL ID into l2p/<l2r-stem>/<ID>.txt in the
validated FLASH tool format (see Atom_ebb arw_frf128_l2p reference).

L2R files are streamed; rows of one cluster must be contiguous (validated).
"""

import argparse
import csv
import glob
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict

from atom_data import custom_cma_input_root, default_atom_collateral_root, default_atom_root

ROOT = default_atom_root("atom_cma")
COLLATERAL_ROOT = default_atom_collateral_root("atom_cma")
CLU_RE = re.compile(r"^(.*?/cma/(?:[^/]+/sram_hip|mem\w*(?:\[\d+\])?(?:/mem(?:\[\d+\])?)?))(?=/|$)")
SEG_RE = re.compile(r"[./]")
IDX_RE = re.compile(r"\[(\d+)\]")
NAME_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)")


def format_coord(val):
    s = f"{round(val, 3):.3f}".rstrip("0")
    if s.endswith("."):
        s += "0"
    return s


def parse_key(text):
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
    candidates = [names for names in groups if is_subsequence(names, tail_names)]
    if len(candidates) == 1:
        return groups[candidates[0]]
    if not candidates and len(groups) == 1:
        return next(iter(groups.values()))
    return None


def normalize_l2r_stem(stem):
    prefix = "abinazmi_l2_cache_4M_"
    if stem.startswith(prefix):
        stem = stem[len(prefix):]
    return {
        "data": "l2data",
        "data_ecc": "l2data_ecc",
        "lru": "l2tag_lru",
        "tsp": "l2tag_tsp",
        "tablewalker": "artblwlkrm",
        "way_patch": "fec",
    }.get(stem, stem)


def normalize_gid(gid, stem):
    if stem == "tablewalker":
        return gid.replace("_tablewalker", "_artblwlkrm")
    if stem == "way_patch":
        return gid.replace("_way_patch", "")

    suffix = normalize_l2r_stem(stem)
    marker = "_abinazmi_l2_cache_4M_"
    if marker in gid:
        base = gid.split(marker, 1)[0]
        if suffix == "l2data":
            return base.replace("_l2", "_l2data")
        if suffix == "l2data_ecc":
            return base.replace("_l2", "_l2data_ecc")
        if suffix in ("l2tag_lru", "l2tag_tsp"):
            variant = suffix.rsplit("_", 1)[1]
            return f"{base}_{variant}" if base.endswith("_l2tag") else f"{base}_{suffix}"
    return gid


def paired_chunk_pairs(mapping, paired_ebbs):
    return sorted({(stem, gid, ebb)
                   for (stem, _), entries in mapping.items()
                   for gid, _, ebb in entries
                   if ebb in paired_ebbs})


def consolidate_paired_chunk(chunk_dir, out_root, stem):
    array_name = normalize_l2r_stem(stem)
    array_dir = os.path.join(out_root, array_name)
    os.makedirs(array_dir, exist_ok=True)

    moved = []
    for current_root, _, names in os.walk(chunk_dir):
        for name in names:
            if not name.endswith(".txt"):
                continue
            source = os.path.join(current_root, name)
            target = os.path.join(array_dir, name)
            if os.path.exists(target):
                raise RuntimeError(f"Canonical L2P output already exists: {target}")
            shutil.move(source, target)
            moved.append((target, name))

    summary_dir = os.path.join(chunk_dir, "summary_and_log")
    target_summary_dir = os.path.join(array_dir, "summary_and_log")
    if os.path.isdir(summary_dir):
        os.makedirs(target_summary_dir, exist_ok=True)
        for name in sorted(os.listdir(summary_dir)):
            source = os.path.join(summary_dir, name)
            if not os.path.isfile(source):
                continue
            target = os.path.join(target_summary_dir, name)
            if name.endswith(".csv"):
                rows = []
                fieldnames = None
                with open(source, encoding="utf-8-sig", newline="") as handle:
                    reader = csv.DictReader(handle)
                    fieldnames = reader.fieldnames
                    rows = list(reader)
                for row in rows:
                    if "L2P_Path" in row:
                        row["L2P_Path"] = os.path.join(array_dir, os.path.basename(row["L2P_Path"]))
                if fieldnames:
                    with open(target, "w", encoding="utf-8", newline="") as handle:
                        writer = csv.DictWriter(handle, fieldnames=fieldnames)
                        writer.writeheader()
                        writer.writerows(rows)
            elif not os.path.exists(target):
                shutil.move(source, target)

    shutil.rmtree(chunk_dir, ignore_errors=True)
    return moved


def detect_paired_arrays(bitmap_dir, ebb_names):
    paired = set()
    for ebb in ebb_names:
        path = os.path.join(bitmap_dir, f"{ebb}_bitmap.csv")
        prefixes = set()
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            next(reader, None)
            for row in reader:
                if not row:
                    continue
                match = re.match(r"^([^\[]+)\[", row[0].strip())
                if match:
                    prefixes.add(match.group(1))
        if {"array", "array_high"}.issubset(prefixes):
            paired.add(ebb)
    return paired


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


def main():
    parser = argparse.ArgumentParser(description="Atom CMA PBIST L2P generation")
    parser.add_argument("-root", default=ROOT, help=f"CMA flow root (default: {ROOT})")
    parser.add_argument("-l2r_dir", help="L2R directory (custom root: sibling atom_rf/l2r or legacy atom_ebb/l2r)")
    parser.add_argument("-bitmap_dir", help="CMA bitmap directory (default: <root>/arw_cma_bitmap_all)")
    parser.add_argument("-udl_dir", help="Existing CMA UDL directory (default: <root>/udl)")
    parser.add_argument("-out", help="New or empty L2P output directory (default: <root>/l2p)")
    parser.add_argument("-ebb", nargs="+", help="CMA bitmap/EBB names to generate")
    parser.add_argument("-l2r_file", action="append", help="Only process matching L2R template stem(s); repeat for multiple templates")
    parser.add_argument("-id", action="append", help="Only process exact logical ID(s); repeat for multiple IDs")
    parser.add_argument("-paired_chunked", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = os.path.abspath(args.root)
    input_root = COLLATERAL_ROOT if root == os.path.abspath(ROOT) else custom_cma_input_root(root)
    l2r_dir = os.path.abspath(args.l2r_dir or os.path.join(input_root, "l2r"))
    selected_ebbs = set(args.ebb or [])
    selected_l2r_files = set(args.l2r_file or [])
    selected_ids = set(args.id or [])
    t0 = time.time()
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    out_root = os.path.abspath(args.out) if args.out else os.path.join(root, "l2p")
    if args.out and os.path.exists(out_root) and (not os.path.isdir(out_root) or os.listdir(out_root)):
        raise SystemExit(f"L2P output directory must be new or empty: {out_root}")
    udl_dir = os.path.abspath(args.udl_dir) if args.udl_dir else os.path.join(root, "udl")
    default_bitmap_dir = os.path.join(input_root, "bitmaps") if root == os.path.abspath(ROOT) else os.path.join(root, "arw_cma_bitmap_all")
    bitmap_dir = os.path.abspath(args.bitmap_dir or default_bitmap_dir)

    # UDL rows: fc_path -> (x, y, orientation)
    udl = {}
    for path in glob.glob(os.path.join(udl_dir, "*", "*_udl_AI.csv")):
        with open(path, encoding="utf-8-sig", newline="") as handle:
            for row in csv.reader(handle):
                if row and row[0].strip():
                    udl[row[1].strip()] = (float(row[3]), float(row[4]), row[5].strip())

    # mapping: (l2r_file, cluster) -> [(id, fc_path, ebb)]
    mapping = defaultdict(list)
    with open(os.path.join(udl_dir, "cma_udl_mapping.csv"), encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            ebb_selected = not selected_ebbs or row["ebb"] in selected_ebbs
            l2r_selected = not selected_l2r_files or row["l2r_file"] in selected_l2r_files
            id_selected = not selected_ids or row["id"] in selected_ids
            if ebb_selected and l2r_selected and id_selected:
                mapping[(row["l2r_file"], row["cluster"])].append((row["id"], row["fc_path"], row["ebb"]))
    found_ebbs = {ebb for entries in mapping.values() for _, _, ebb in entries}
    missing_ebbs = selected_ebbs - found_ebbs
    if missing_ebbs:
        raise SystemExit(f"No CMA UDL mapping found for selected bitmap(s): {', '.join(sorted(missing_ebbs))}")
    files = sorted({f for f, _ in mapping})

    paired_ebbs = detect_paired_arrays(bitmap_dir, found_ebbs)
    if paired_ebbs and not args.paired_chunked and not selected_l2r_files and not selected_ids:
        os.makedirs(out_root, exist_ok=True)
        pairs = paired_chunk_pairs(mapping, paired_ebbs)
        print(f"Paired-array EBBs detected: {', '.join(sorted(paired_ebbs))}")
        print(f"Running {len(pairs)} template/ID chunks to bound memory and temp staging")
        script_path = os.path.abspath(__file__)
        failed_chunks = []
        for index, (stem, gid, ebb) in enumerate(pairs, 1):
            chunk_dir = os.path.join(out_root, f"{normalize_l2r_stem(stem)}__{gid}")
            if os.path.exists(chunk_dir) and os.listdir(chunk_dir):
                raise SystemExit(f"Paired-array chunk directory is not empty: {chunk_dir}")
            os.makedirs(chunk_dir, exist_ok=True)
            command = [sys.executable, script_path,
                       "-root", root, "-l2r_dir", l2r_dir,
                       "-bitmap_dir", bitmap_dir, "-udl_dir", udl_dir,
                       "-out", chunk_dir, "-ebb", ebb,
                       "-l2r_file", stem, "-id", gid, "-paired_chunked"]
            print(f"[{index}/{len(pairs)}] {stem} / {gid}")
            result = subprocess.run(command)
            if result.returncode:
                failed_chunks.append(f"{stem} / {gid} / {ebb}")
            else:
                consolidate_paired_chunk(chunk_dir, out_root, stem)
                print(f"  consolidated -> {normalize_l2r_stem(stem)}")
        if failed_chunks:
            print("Failed paired-array chunks:")
            for chunk in failed_chunks:
                print(f"  {chunk}")
            sys.exit(1)
        sys.exit(0)

    bitmap_cache = {}
    opened = set()
    summary_rows = []
    failed = False

    import tempfile
    for stem in files:
        l2r_path = os.path.join(l2r_dir, f"{stem}.csv")
        try:
            l2r_bytes = os.path.getsize(l2r_path)
        except OSError:
            l2r_bytes = 0
        if l2r_bytes >= 100 * 1024 * 1024:
            print(f"Large L2R template: {stem}.csv ({l2r_bytes / 1024 / 1024:.1f} MiB); scanning in progress")
        l2r_rows = 0
        tail_cache = {}
        with tempfile.TemporaryDirectory(prefix=f"cma_l2p_{stem}_") as tmp:
            buffers = defaultdict(list)   # (cluster, gid) -> pending lines
            counts = defaultdict(int)     # (cluster, gid) -> written lines
            missing = defaultdict(int)    # (cluster, gid) -> unmapped rows
            rows_per_clu = defaultdict(int)
            tmp_files = {}
            order = []
            tail_names_by_clu = {}

            def flush(key):
                if key not in tmp_files:
                    tmp_files[key] = os.path.join(tmp, f"b{len(tmp_files):05d}.txt")
                with open(tmp_files[key], "a", encoding="utf-8", newline="\n") as h:
                    h.write("\n".join(buffers[key]))
                    h.write("\n")
                counts[key] += len(buffers[key])
                buffers[key].clear()

            with open(os.path.join(l2r_dir, f"{stem}.csv"), encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle)
                head = next(reader)
                header = ",".join(h.lstrip("#").strip() for h in head[:-1])
                l2r_processed = 0
                for row in reader:
                    l2r_processed += 1
                    if l2r_processed % 500000 == 0:
                        print(f"  {stem}: scanned {l2r_processed:,} L2R rows")
                    if not row or len(row) < 2:
                        continue
                    signal = row[-1].strip()
                    m = CLU_RE.match(signal)
                    if not m:
                        continue
                    clu = m.group(1)
                    insts = mapping.get((stem, clu))
                    if not insts:
                        continue
                    if clu not in tail_names_by_clu:
                        order.append(clu)
                    tail = signal[len(clu):].lstrip("/")
                    if clu not in tail_names_by_clu:
                        tail_names_by_clu[clu] = "/".join(parse_key(tail)[0])
                    rows_per_clu[clu] += 1
                    cols = ",".join(row[:-1])
                    for gid, fc_path, ebb in insts:
                        ck = (ebb, tail)
                        if ck in tail_cache:
                            cell = tail_cache[ck]
                        else:
                            if ebb not in bitmap_cache:
                                bitmap_cache[ebb] = load_bitmap(os.path.join(bitmap_dir, f"{ebb}_bitmap.csv"))
                            names, idx = parse_key(tail)
                            grp = bitmap_group(bitmap_cache[ebb][0], names)
                            cell = grp.get(idx) if grp else None
                            tail_cache[ck] = cell
                        if cell is None:
                            missing[(clu, gid)] += 1
                            continue
                        x0, y0, orient = udl[fc_path]
                        fx, fy = transform(orient, x0, y0, cell[0], cell[1])
                        key = (clu, gid)
                        buffers[key].append(f"{cols},{format_coord(fx)},{format_coord(fy)}")
                        if len(buffers[key]) >= 50000:
                            flush(key)
            for key in list(buffers):
                if buffers[key]:
                    flush(key)
            print(f"  {stem}: scanned {l2r_processed:,} L2R rows")

            # assemble per-ID output files, blocks in cluster order
            for clu in order:
                for gid, fc_path, ebb in mapping[(stem, clu)]:
                    key = (clu, gid)
                    bits = counts.get(key, 0)
                    miss = missing.get(key, 0)
                    x0, y0, orient = udl[fc_path]
                    bm_id = bitmap_cache[ebb][1]
                    output_gid = normalize_gid(gid, stem)
                    out_dir = os.path.join(out_root, normalize_l2r_stem(stem))
                    os.makedirs(out_dir, exist_ok=True)
                    out_file = os.path.join(out_dir, f"{output_gid}.txt")
                    mode = "a" if out_file in opened else "w"
                    inst = clu.split("/cma/")[0].split("/")[-1] + "/cma/" + clu.split("/cma/")[1]
                    with open(out_file, mode, encoding="utf-8", newline="\n") as out:
                        if mode == "a":
                            out.write("\n")
                        out.write(f"# {output_gid}\n")
                        out.write(f"# Total bits                  : {bits}\n")
                        out.write(f"# Rotation                    : {orient}\n")
                        out.write(f"# EBB Name                    : {ebb}\n")
                        out.write(f"# L2R file(s)                 : {stem}.csv\n")
                        out.write(f"# Bitmap file(s)              : {ebb}_bitmap.csv\n")
                        out.write(f"# FC Path                     : {fc_path}\n")
                        out.write(f"# L2R Identifier(s)   1       : {inst} & {tail_names_by_clu.get(clu, '')}\n")
                        out.write(f"# Bitmap Identifier(s)        : {bm_id}\n\n")
                        out.write(f"#{header},FC_X,FC_Y\n")
                        if key in tmp_files:
                            with open(tmp_files[key], encoding="utf-8") as src:
                                for chunk in iter(lambda: src.read(1 << 20), ""):
                                    out.write(chunk)
                    opened.add(out_file)
                    status = "Generated" if bits and not miss else "Failed"
                    if miss:
                        print(f"{gid}: {miss}/{rows_per_clu[clu]} unmapped rows for cluster ...{clu[-50:]}")
                    summary_rows.append([output_gid, status, out_file, bits, fc_path, f'"{inst}"',
                                         f'"{bm_id}"', ebb, f'"{ebb}_bitmap.csv"', f'"{stem}.csv"',
                                         f'"{bitmap_dir}"', f'"{l2r_dir}"'])
        n = len([r for r in summary_rows if r[9] == f'"{stem}.csv"'])
        print(f"{stem:<30} {len(order):4} cluster(s) -> {n} block(s)")
        failed = failed or any(r[1] != "Generated" for r in summary_rows)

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
    total_bits = sum(int(r[3]) for r in summary_rows)
    print(f"\nblocks: {len(summary_rows)}, L2P files: {len(opened)}, total bits: {total_bits}")
    print(f"Summary: {summary_path}")
    minutes = (time.time() - t0) / 60
    runtime_dir = os.path.join(root, "runtime")
    os.makedirs(runtime_dir, exist_ok=True)
    with open(os.path.join(runtime_dir, "flow_timing.csv"), "a", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerow(["l2p", started, f"{minutes:.3f}", len(files), "fail" if failed else "ok"])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
