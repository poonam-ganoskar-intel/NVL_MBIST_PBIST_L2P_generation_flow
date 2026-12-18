#!/usr/bin/env python3
"""
L2P Generation Script
Generates Logical-to-Physical (L2P) mapping files by combining:
  1. UDL CSV: Memory ID, Full Chip Path, EBB macro template, Origin (X, Y), and Orientation.
  2. L2R CSVs: Logical coordinates (Bank, Row, Col, Bit) mapped to schematic net paths.
  3. Bitmap files: Macro transistor relative offsets mapped to array[ysel][row][io].

Author: pganoska
"""

import argparse
from collections import Counter
import csv
import logging
import os
import re
import sys
import tempfile
import time

def setup_logger(output_dir: str, suffix: str = ""):
    logger = logging.getLogger("L2P_Generation")
    logger.setLevel(logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s   %(name)-25s %(funcName)-25s %(levelname)-10s %(message)s",
        datefmt="%m/%d/%y %H:%M:%S"
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    log_dir = os.path.join(output_dir, "summary_and_log")
    os.makedirs(log_dir, exist_ok=True)
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    log_name = f"intel_l2p_generic_script_{timestamp}{suffix}.log"
    log_path = os.path.join(log_dir, log_name)
    file_handler = logging.FileHandler(log_path, mode="w", encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return logger


def format_coord(val: float) -> str:
    """Format floating point coordinate matching Intel L2P format (at least 1 decimal, up to 3 decimals)."""
    s = f"{round(val, 3):.3f}".rstrip("0")
    if s.endswith("."):
        s += "0"
    return s


def resolve_bitmap_path(bitmap_dir: str, ebb: str, extension: str):
    """Resolve the actual bitmap filename for an EBB across the common naming variants."""
    ext = extension.lstrip(".")
    candidates = []
    plain = f"{ebb}.{ext}"
    candidates.extend([
        os.path.join(bitmap_dir, plain),
        os.path.join(bitmap_dir, ebb, plain),
        os.path.join(bitmap_dir, f"{ebb}_{ext}"),
        os.path.join(bitmap_dir, ebb, f"{ebb}_{ext}"),
        os.path.join(bitmap_dir, f"{ebb}_mbist.{ext}"),
        os.path.join(bitmap_dir, ebb, f"{ebb}_mbist.{ext}"),
        os.path.join(bitmap_dir, f"{ebb}_bitmap.{ext}"),
        os.path.join(bitmap_dir, ebb, f"{ebb}_bitmap.{ext}"),
    ])
    if os.path.isdir(bitmap_dir):
        for name in sorted(set(os.listdir(bitmap_dir))):
            if name.startswith(f"{ebb}") and name.endswith(f".{ext}"):
                candidates.append(os.path.join(bitmap_dir, name))
        nested = os.path.join(bitmap_dir, ebb)
        if os.path.isdir(nested):
            for name in sorted(set(os.listdir(nested))):
                if name.startswith(f"{ebb}") and name.endswith(f".{ext}"):
                    candidates.append(os.path.join(nested, name))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


def load_bitmap(bitmap_path: str):
    """
    Loads a .bitmap file and returns:
      - bm_map: dict of 'array[ysel][row][io]' -> (x_rel: float, y_rel: float)
      - identifier: unique bitmap array identifier (e.g., 'array')
      - total_entries: total number of bitmap entries
    """
    bm_map = {}
    identifier = "array"
    total_entries = 0

    with open(bitmap_path, "r", encoding="utf-8-sig") as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) >= 4 and parts[3].startswith("array["):
                target = parts[3]
                x_rel = float(parts[1])
                y_rel = float(parts[2])
                bm_map[target] = (x_rel, y_rel)
                total_entries += 1
                if "[" in target:
                    identifier = target.split("[")[0]

    return bm_map, identifier, total_entries


def parse_arguments():
    parser = argparse.ArgumentParser(description="Generate L2P mapping files from UDL, L2R and Bitmap.")
    parser.add_argument("-udl", required=True, help="Path to UDL CSV file")
    parser.add_argument("-bitmap_dir", required=True, help="Directory containing .bitmap files")
    parser.add_argument("-l2r_dir", required=True, help="Directory containing L2R CSV files")
    parser.add_argument("-o", "--output_dir", required=True, help="Output directory for generated L2P files")
    parser.add_argument("-bitmapextension", default="bitmap", help="Bitmap file extension (default: bitmap)")
    parser.add_argument("-suffix", default="_AI", help="Suffix for generated output files (default: _AI)")
    parser.add_argument("-rtl_map", help="Existing RTL-to-EBB CSV for exact CCF physical-instance matching")
    parser.add_argument("-sram", action="store_true", help="Use verified SRAM mapping and cell-center .map coordinates")
    return parser.parse_args()


def canonical_ccf_path(path):
    path = path.replace("llctagEven", "llctag0").replace("llctagOdd", "llctag1")
    path = path.replace("cbobEven", "cbob0").replace("cbobOdd", "cbob1")
    match = re.search(r"(?:^|\.)(?:llctag\d+|cbob\d+|llcdatac\d+h\d+)\.", path)
    if not match:
        return None
    path = path[match.start():].lstrip(".")
    for wrapper in ("llctag_inst.", "cbob_inst.", "llcdatahf_inst."):
        path = path.replace(wrapper, "")
    path = re.sub(r"^(llctag|cbob)\d+\.", r"\g<1>0.", path)
    path = re.sub(r"^llcdatac\d+h", "llcdatac0h", path)
    return re.sub(r"[^a-zA-Z0-9]", "", path)


def generate_from_rtl_map(args, entries, logger):
    with open(args.rtl_map, encoding="utf-8-sig", newline="") as source:
        rtl_rows = list(csv.DictReader(source))
    rtl_by_fc = {row["fc_ebb_path"]: row for row in rtl_rows}
    families = {
        marker for marker in (".cv_array[", ".stmap_array[", ".lru_array[", ".tag_bnk[", ".datbnk_way[")
        if any(marker in row["RTL"] for row in rtl_rows)
    }
    if ".cv_array[" in families or ".stmap_array[" in families:
        families.update((".cv_array[", ".stmap_array["))
    wanted = {}
    entry_keys = []
    for entry in entries:
        reference = rtl_by_fc.get(entry["fc_path"])
        if not reference or reference["EBB"] != entry["ebb"]:
            raise ValueError(f"Missing RTL mapping for {entry['fc_path']}")
        key = canonical_ccf_path(reference["RTL"])
        if key is None:
            raise ValueError(f"Unsupported CCF RTL path: {reference['RTL']}")
        entry["rtl"] = reference["RTL"]
        wanted.setdefault(key, []).append(entry)
        entry_keys.append(key)

    ebb_names = {entry["ebb"] for entry in entries}
    if len(ebb_names) != 1:
        raise ValueError("RTL-map mode requires one bitmap per invocation")
    ebb = next(iter(ebb_names))
    bitmap_path = resolve_bitmap_path(args.bitmap_dir, ebb, args.bitmapextension)
    bitmap_name = os.path.basename(bitmap_path)
    bitmap, identifier, bitmap_bits = load_bitmap(bitmap_path)
    if not bitmap:
        raise ValueError(f"Empty bitmap: {bitmap_path}")

    coverage = []
    with tempfile.TemporaryDirectory(prefix="ccf_l2p_") as staging:
        spool_paths = {}
        spool_handles = {}
        spool_writers = {}
        source_names = {}
        source_prefixes = {}
        try:
            for filename in sorted(os.listdir(args.l2r_dir)):
                if not filename.startswith("llc_") or not filename.endswith(".csv"):
                    continue
                path = os.path.join(args.l2r_dir, filename)
                logger.info(f"Checking L2R physical instances: {filename}")
                with open(path, encoding="utf-8-sig", newline="") as source:
                    reader = csv.reader(source)
                    next(reader, None)
                    first_row = next(reader, None)
                    if first_row is None or not any(marker in first_row[4] for marker in families):
                        continue
                    source.seek(0)
                    reader = csv.reader(source)
                    next(reader, None)
                    prefix_keys = {}
                    for row in reader:
                        if len(row) < 5:
                            continue
                        prefix, separator, tail = row[4].strip().rpartition(".array[")
                        if not separator:
                            continue
                        if prefix not in prefix_keys:
                            prefix_keys[prefix] = canonical_ccf_path(prefix)
                        key = prefix_keys[prefix]
                        if key not in wanted:
                            continue
                        target = "array[" + tail
                        if ".data[" in target:
                            target = target.replace(".data[", "[")
                        if key not in spool_paths:
                            spool_path = os.path.join(staging, f"source_{len(spool_paths)}.csv")
                            spool_paths[key] = spool_path
                            spool_handles[key] = open(spool_path, "w", newline="", encoding="utf-8")
                            spool_writers[key] = csv.writer(spool_handles[key])
                            source_names[key] = set()
                        spool_writers[key].writerow((filename, *row[:4], target))
                        source_names[key].add(filename)
                        source_prefixes.setdefault((key, filename), prefix)
        finally:
            for handle in spool_handles.values():
                handle.close()

        missing = wanted.keys() - spool_paths.keys()
        if missing:
            missing_paths = [entry["fc_path"] for key in missing for entry in wanted[key]]
            raise ValueError(f"No complete L2R physical instance for {len(missing_paths)} memories: {missing_paths[:5]}")

        mapped_bits = {}
        unused_bitmap_bits = {}
        for key, spool_path in spool_paths.items():
            targets_by_source = {}
            row_counts = {}
            all_targets = set()
            with open(spool_path, newline="", encoding="utf-8") as spool:
                for filename, bank, row_index, column, bit, target in csv.reader(spool):
                    if target not in bitmap:
                        raise ValueError(f"Bitmap target not found for {filename}: {target}")
                    targets = targets_by_source.setdefault(filename, set())
                    if target in targets:
                        raise ValueError(f"Duplicate L2R bitmap target in {filename}: {target}")
                    targets.add(target)
                    all_targets.add(target)
                    row_counts[filename] = row_counts.get(filename, 0) + 1
            if any(row_counts[name] != len(targets) for name, targets in targets_by_source.items()):
                raise ValueError(f"Duplicate logical rows in CCF L2R sources for {key}")

            rtl_paths = [entry["rtl"] for entry in wanted[key]]
            paired_array = any(".cv_array[" in path or ".stmap_array[" in path for path in rtl_paths)
            if paired_array:
                if len(source_names[key]) < 2:
                    raise ValueError(f"Missing companion L2R slice for {rtl_paths[0]}")
            mapped_bits[key] = sum(row_counts.values())
            unused_bitmap_bits[key] = bitmap_bits - len(all_targets)

        staged_outputs = {}
        initialized_outputs = set()
        total_bits = Counter()
        for entry, key in zip(entries, entry_keys):
            total_bits[entry["id"]] += mapped_bits[key]
        for entry, key in zip(entries, entry_keys):
            output_path = os.path.join(args.output_dir, f"{entry['id']}{args.suffix}.txt")
            if entry["id"] not in staged_outputs:
                temporary_path = output_path + ".partial"
                staged_outputs[entry["id"]] = (temporary_path, output_path)
            temporary_path, output_path = staged_outputs[entry["id"]]
            first_instance = entry["id"] not in initialized_outputs
            mode = "a" if not first_instance else "w"
            source_list = sorted(source_names[key])
            source_text = ",".join(source_list)
            prefixes = [source_prefixes[(key, name)] for name in source_list]
            preferred_marker = ".stmap_array[" if ".stmap_array[" in entry["rtl"] else ".cv_array["
            identifier_prefix = next(
                (prefix for prefix in prefixes if preferred_marker in prefix), prefixes[0]
            )
            orientation = entry["orientation"]
            signs = {
                "ROT_0_REF_0": (1, 1), "ROT_180_REF_X": (-1, 1),
                "ROT_180_REF_0": (-1, -1), "ROT_0_REF_X": (1, -1),
            }
            if orientation not in signs:
                raise ValueError(f"Unsupported orientation: {orientation}")
            sign_x, sign_y = signs[orientation]
            with open(temporary_path, mode, encoding="utf-8", newline="") as output:
                if first_instance:
                    output.write(
                        f"# {entry['id']}\n# Total bits                  : {total_bits[entry['id']]}\n"
                        f"# Rotation                    : {orientation}\n# EBB Name                    : {ebb}\n"
                        f"# L2R file(s)                 : {source_text}\n# Bitmap file(s)              : {bitmap_name}\n"
                        f"# FC Path                     : {entry['fc_path']}\n"
                        f"# L2R Identifier(s)   1       : {identifier_prefix} & array\n"
                        f"# Bitmap Identifier(s)        : {identifier}\n\n"
                        "Bank,Row,Col,Bit,FC_X,FC_Y\n"
                    )
                with open(spool_paths[key], newline="", encoding="utf-8") as spool:
                    for filename, bank, row_index, column, bit, target in csv.reader(spool):
                        relative_x, relative_y = bitmap[target]
                        output.write(
                            f"{bank},{row_index},{column},{bit},"
                            f"{format_coord(entry['x0'] + sign_x * relative_x)},"
                            f"{format_coord(entry['y0'] + sign_y * relative_y)}\n"
                        )
            initialized_outputs.add(entry["id"])
            coverage.append((
                entry["id"], ebb, entry["fc_path"], source_text, mapped_bits[key],
                bitmap_bits, output_path, unused_bitmap_bits[key],
            ))
            logger.info(f"L2P instance appended: {output_path} ({mapped_bits[key]} bits)")

        for temporary_path, output_path in staged_outputs.values():
            os.replace(temporary_path, output_path)

    coverage_path = os.path.join(args.output_dir, "l2p_generation_check_status.csv")
    with open(coverage_path, "w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(("MemoryID", "EBB", "FCPath", "L2RFile", "MappedBits", "BitmapBits", "OutputFile", "UnusedBitmapBits"))
        writer.writerows(coverage)
    logger.info(f"All {len(coverage)} CCF memory instances generated across {len(staged_outputs)} L2P files")


def main():
    args = parse_arguments()
    os.makedirs(args.output_dir, exist_ok=True)
    logger = setup_logger(args.output_dir, suffix=args.suffix)

    user = os.environ.get("USER") or os.environ.get("USERNAME") or "user"
    logger.info(f"{user} invoked intel_l2p_generic_script")
    logger.info(f"Command used: {' '.join(sys.argv)}")

    # 1. Read UDL file
    if not os.path.exists(args.udl):
        logger.error(f"UDL file not found: {args.udl}")
        sys.exit(1)

    udl_entries = []
    with open(args.udl, "r", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        for row in reader:
            if not row or not row[0].strip() or row[0].startswith("#"):
                continue
            # Row format: ID, FC EBB Path, EBB, ORIGIN_FC-X, ORIGIN_FC-Y, ORIENTATION
            if len(row) >= 6:
                udl_entries.append({
                    "id": row[0].strip(),
                    "fc_path": row[1].strip(),
                    "ebb": row[2].strip(),
                    "x0": float(row[3].strip()),
                    "y0": float(row[4].strip()),
                    "orientation": row[5].strip(),
                })

    logger.info(f"Loaded {len(udl_entries)} memories from UDL: {args.udl}")

    if args.sram:
        if not args.rtl_map:
            raise ValueError("SRAM generation requires -rtl_map")
        from sram_l2p import generate
        generate(args, udl_entries, logger)
        return

    id_counts = Counter(entry["id"] for entry in udl_entries)
    for instance_index, entry in enumerate(udl_entries, 1):
        if id_counts[entry["id"]] > 1 and not args.rtl_map:
            entry["id"] = f"{entry['id']}_INST{instance_index:04d}"

    if args.rtl_map:
        generate_from_rtl_map(args, udl_entries, logger)
        return

    # 2. Cache bitmaps to avoid re-reading for each memory instance
    bitmap_cache = {}
    l2r_cache = {}

    # Pre-index L2R files
    l2r_files = {}
    if os.path.exists(args.l2r_dir):
        for fname in os.listdir(args.l2r_dir):
            if fname.endswith(".csv"):
                l2r_files[fname] = os.path.join(args.l2r_dir, fname)

    # 3. Process each memory entry
    schematic_re = re.compile(r"(array\[\d+\]\[\d+\])\.data\[(\d+)\]")
    direct_array_re = re.compile(r"(array(?:\[\d+\]){2,4})$")

    for entry in udl_entries:
        mem_id = entry["id"]
        fc_path = entry["fc_path"]
        ebb = entry["ebb"]
        x0 = entry["x0"]
        y0 = entry["y0"]
        orientation = entry["orientation"]

        logger.info(f"Generating L2P {mem_id}")

        # Find matching bitmap
        bitmap_path = resolve_bitmap_path(args.bitmap_dir, ebb, args.bitmapextension)
        if not os.path.exists(bitmap_path):
            logger.error(f"Bitmap file not found: {bitmap_path}")
            continue

        if ebb not in bitmap_cache:
            logger.info(f"Reading bitmap file: {bitmap_path}")
            bm_map, bm_id, total_bm_bits = load_bitmap(bitmap_path)
            bitmap_cache[ebb] = (bm_map, bm_id, total_bm_bits)
        else:
            bm_map, bm_id, total_bm_bits = bitmap_cache[ebb]

        # Find matching L2R file
        id_tokens = mem_id.split("_")
        wbp_token = next((t for t in id_tokens if t.startswith("WBP")), "")
        mem_token = next((t for t in id_tokens if t.startswith("MEM")), "")

        matched_l2r_filename = None
        for fname in l2r_files:
            if wbp_token and mem_token:
                if f"_{wbp_token}_" in fname and fname.endswith(f"_{mem_token}.csv"):
                    matched_l2r_filename = fname
                    break
            elif mem_id in fname:
                matched_l2r_filename = fname
                break

        if not matched_l2r_filename:
            logger.error(f"No matching L2R file found for memory ID: {mem_id}")
            continue

        l2r_path = l2r_files[matched_l2r_filename]
        logger.info(f"L2P matching L2R: {matched_l2r_filename} and bitmap: {os.path.basename(bitmap_path)}")

        # Cache parsed L2R rows that map to this bitmap; INTP expands one L2R
        # memory to many physical instances with different FC origins.
        cache_key = (l2r_path, ebb)
        if cache_key not in l2r_cache:
            matched_l2r_rows = []
            l2r_identifier = ""
            total_l2r_bits = 0

            with open(l2r_path, "r", encoding="utf-8-sig") as f_l2r:
                reader = csv.reader(f_l2r)
                next(reader, None)  # Bank,Row,Col,Bit,SchematicPath

                for row in reader:
                    if not row or len(row) < 5:
                        continue
                    bank, r_idx, col, bit, sch_path = row[0], row[1], row[2], row[3], row[4]
                    total_l2r_bits += 1

                    if not l2r_identifier:
                        idx = sch_path.rfind(".array[")
                        if idx != -1:
                            prefix = sch_path[:idx]
                            l2r_identifier = f"{prefix} & array.data"
                        else:
                            l2r_identifier = sch_path

                    schematic_path = sch_path.strip()
                    match = schematic_re.search(schematic_path)
                    if match:
                        target = f"{match.group(1)}[{match.group(2)}]"
                    else:
                        direct_match = direct_array_re.search(schematic_path)
                        if not direct_match:
                            continue
                        target = direct_match.group(1)
                    if target in bm_map:
                        bm_x, bm_y = bm_map[target]
                        matched_l2r_rows.append(
                            (bank, r_idx, col, bit, bm_x, bm_y)
                        )

            l2r_cache[cache_key] = (
                l2r_identifier,
                total_l2r_bits,
                matched_l2r_rows,
            )

        l2r_identifier, total_l2r_bits, matched_l2r_rows = l2r_cache[cache_key]
        l2p_lines = []
        for bank, r_idx, col, bit, bm_x, bm_y in matched_l2r_rows:
            if orientation == "ROT_180_REF_X":
                fc_x = x0 - bm_x
                fc_y = y0 + bm_y
            elif orientation == "ROT_0_REF_0":
                fc_x = x0 + bm_x
                fc_y = y0 + bm_y
            elif orientation == "ROT_180_REF_0":
                fc_x = x0 - bm_x
                fc_y = y0 - bm_y
            elif orientation == "ROT_0_REF_X":
                fc_x = x0 + bm_x
                fc_y = y0 - bm_y
            else:
                fc_x = x0 + bm_x
                fc_y = y0 + bm_y

            l2p_lines.append(
                f"{bank},{r_idx},{col},{bit},{format_coord(fc_x)},{format_coord(fc_y)}\n"
            )

        # Write output L2P file with suffix
        out_filename = f"{mem_id}{args.suffix}.txt"
        out_l2p_file = os.path.join(args.output_dir, out_filename)
        with open(out_l2p_file, "w", encoding="utf-8") as f_out:
            f_out.write(f"# {mem_id}\n")
            f_out.write(f"# Total bits                  : {total_l2r_bits}\n")
            f_out.write(f"# Rotation                    : {orientation}\n")
            f_out.write(f"# EBB Name                    : {ebb}\n")
            f_out.write(f"# L2R file(s)                 : {matched_l2r_filename}\n")
            f_out.write(f"# Bitmap file(s)              : {os.path.basename(bitmap_path)}\n")
            f_out.write(f"# FC Path                     : {fc_path}\n")
            f_out.write(f"# L2R Identifier(s)   1       : {l2r_identifier}\n")
            f_out.write(f"# Bitmap Identifier(s)        : {bm_id}\n\n")
            f_out.write("Bank,Row,Col,Bit,FC_X,FC_Y\n")
            f_out.writelines(l2p_lines)

        logger.info(f"L2P generated successfully: {out_l2p_file} ({len(l2p_lines)} bits)")

    logger.info("All L2P files generated successfully!")


if __name__ == "__main__":
    main()
