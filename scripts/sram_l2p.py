"""Strict SRAM generation from physical-instance mapping evidence and cell-center bitmaps."""

import csv
import os
import tempfile
from collections import defaultdict
from pathlib import Path

from generate_l2p import format_coord, resolve_bitmap_path


def load_cell_centers(path):
    centers = {}
    with open(path, encoding="utf-8-sig", newline="") as source:
        for line in source:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            row = next(csv.reader([line], skipinitialspace=True))
            if len(row) not in (8, 10):
                raise ValueError(f"Invalid SRAM bitmap row in {path}")
            target = row[-2].strip().replace("/", ".")
            bounds = [float(value) for value in row[-1].strip().split(":")]
            if len(bounds) != 4 or bounds[2] < bounds[0] or bounds[3] < bounds[1]:
                raise ValueError(f"Invalid cell bounds in {path}: {row[-1]}")
            if target in centers:
                raise ValueError(f"Duplicate bitmap target: {target}")
            centers[target] = ((bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2)
    if not centers:
        raise ValueError(f"Empty SRAM bitmap: {path}")
    return centers


def generate(args, entries, logger):
    with open(args.rtl_map, encoding="utf-8-sig", newline="") as source:
        mappings = list(csv.DictReader(source))
    by_fc = {row["fc_ebb_path"]: row for row in mappings}
    if len(by_fc) != len(mappings) or not entries or len(entries) != len(mappings):
        raise ValueError("UDL and mapping must cover the same unique physical instances")
    seen = set()
    ebbs = {entry["ebb"] for entry in entries}
    if len(ebbs) != 1:
        raise ValueError("SRAM generation requires one EBB per invocation")
    ebb = next(iter(ebbs))
    bitmap_path = resolve_bitmap_path(args.bitmap_dir, ebb, args.bitmapextension)
    bitmap = load_cell_centers(bitmap_path)
    grouped = defaultdict(list)
    for entry in entries:
        reference = by_fc.get(entry["fc_path"])
        if reference is None or entry["fc_path"] in seen or reference["EBB"] != ebb:
            raise ValueError(f"Invalid UDL physical instance: {entry['fc_path']}")
        if entry["id"] != "_".join(reference[key] for key in ("BP", "WBP", "MEM")):
            raise ValueError(f"UDL/mapping ID mismatch: {entry['id']}")
        seen.add(entry["fc_path"])
        grouped[reference["l2r_file"]].append((entry, reference))
    counts = {}
    coverage = []
    signs = {"ROT_0_REF_0": (1, 1), "ROT_180_REF_X": (-1, 1),
             "ROT_180_REF_0": (-1, -1), "ROT_0_REF_X": (1, -1)}
    with tempfile.TemporaryDirectory(prefix="sram_l2p_") as work:
        spools = {}
        for filename, instances in grouped.items():
            path = Path(args.l2r_dir) / filename
            if Path(filename).name != filename:
                raise ValueError(f"Invalid L2R filename: {filename}")
            wanted = {reference["l2r_instance"] for _, reference in instances}
            handles = {}
            writers = {}
            logical_seen = set()
            prefix_counts = defaultdict(int)
            target_seen = defaultdict(set)
            try:
                for prefix in wanted:
                    spool = Path(work) / f"{len(spools)}.csv"
                    spools[(filename, prefix)] = spool
                    handles[prefix] = spool.open("w", encoding="utf-8", newline="")
                    writers[prefix] = csv.writer(handles[prefix])
                with path.open(encoding="utf-8-sig", newline="") as source:
                    reader = csv.DictReader(source)
                    for row in reader:
                        prefix, separator, target = row["SchematicPath"].partition(".super_bank_gen[")
                        prefix = prefix.removeprefix("nhmpkg.core_top.core.")
                        if prefix not in wanted:
                            continue
                        if not separator:
                            raise ValueError(f"Invalid L2R hierarchy in {filename}")
                        target = "super_bank_gen[" + target
                        if target not in bitmap:
                            raise ValueError(f"Unmapped bitmap target in {filename}: {target}")
                        logical = tuple(int(row[key]) for key in ("Bank", "Row", "Col", "Bit"))
                        if logical in logical_seen or target in target_seen[prefix]:
                            raise ValueError(f"Duplicate logical/physical bit in {filename}: {prefix}")
                        logical_seen.add(logical)
                        prefix_counts[prefix] += 1
                        target_seen[prefix].add(target)
                        writers[prefix].writerow((*logical, *bitmap[target]))
                for entry, reference in instances:
                    prefix = reference["l2r_instance"]
                    count = prefix_counts[prefix]
                    if not count or count != int(reference["l2r_rows"]):
                        raise ValueError(f"Incomplete L2R coverage: {filename} {prefix}: {count}")
                    counts[entry["fc_path"]] = count
            finally:
                for handle in handles.values():
                    handle.close()
            logger.info(f"Validated {filename}: {len(wanted)} physical instances")

        by_id = defaultdict(list)
        for instances in grouped.values():
            for entry, reference in instances:
                by_id[entry["id"]].append((entry, reference))
        staged = []
        for memory_id, instances in by_id.items():
            output_path = Path(args.output_dir) / f"{memory_id}{args.suffix}.txt"
            partial = output_path.with_suffix(".txt.partial")
            total = sum(counts[entry["fc_path"]] for entry, _ in instances)
            with partial.open("w", encoding="utf-8", newline="") as output:
                output.write(f"# {memory_id}\n# Total bits : {total}\n# EBB Name : {ebb}\n"
                             f"# Bitmap file : {Path(bitmap_path).name}\n"
                             "# Coordinate convention : bit-cell bounding-box center\n")
                for entry, reference in instances:
                    output.write(f"# FC Path : {entry['fc_path']}\n"
                                 f"# Rotation : {entry['orientation']}\n"
                                 f"# L2R file : {reference['l2r_file']}\n")
                output.write("\nBank,Row,Col,Bit,FC_X,FC_Y\n")
                for entry, reference in instances:
                    if entry["orientation"] not in signs:
                        raise ValueError(f"Unsupported orientation: {entry['orientation']}")
                    sx, sy = signs[entry["orientation"]]
                    with spools[(reference["l2r_file"], reference["l2r_instance"])].open(
                            encoding="utf-8", newline="") as source:
                        for bank, row, col, bit, x, y in csv.reader(source):
                            output.write(f"{bank},{row},{col},{bit},"
                                         f"{format_coord(entry['x0'] + sx * float(x))},"
                                         f"{format_coord(entry['y0'] + sy * float(y))}\n")
                    coverage.append([memory_id, ebb, entry["fc_path"], reference["l2r_file"],
                                     counts[entry["fc_path"]], len(bitmap), str(output_path), "Generated"])
            staged.append((partial, output_path))
        for partial, output_path in staged:
            os.replace(partial, output_path)
    summary = Path(args.output_dir) / "summary_and_log" / "l2p_generation_summary_sram.csv"
    with summary.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["MemoryID", "EBB", "FCPath", "L2RFile", "MappedBits", "BitmapBits",
                         "OutputFile", "L2P_Generation_Status"])
        writer.writerows(coverage)
    logger.info(f"Validated SRAM L2P: {len(coverage)} instances, {len(staged)} files")
