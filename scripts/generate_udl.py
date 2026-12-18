#!/usr/bin/env python3
"""
UDL Generation Script
Generates User-Defined List (UDL) CSV and EBB mapping table by matching RTL hierarchy
paths from an Array List CSV with physical layout paths from a Full Chip (FC) extract CSV.
"""

import argparse
import csv
import logging
import os
import re
import sys

try:
    from rapidfuzz import fuzz
    HAS_RAPIDFUZZ = True
except ImportError:
    import difflib
    HAS_RAPIDFUZZ = False


def setup_logger(output_dir: str, suffix: str = ""):
    logger = logging.getLogger("UDL_Generation")
    logger.setLevel(logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s   %(name)-25s %(funcName)-30s %(levelname)-10s %(message)s",
        datefmt="%m/%d/%y %H:%M:%S"
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    log_name = f"UDL_Generation{suffix}.log"
    log_path = os.path.join(output_dir, log_name)
    file_handler = logging.FileHandler(log_path, mode="w", encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return logger


def clean_path_for_matching(path: str) -> str:
    s = path.strip()
    s = s.replace("/", "_").replace(".", "_")
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"_interface_inst$", "", s)
    s = re.sub(r"_subwrap$", "", s)
    return s.strip("_")


def calculate_similarity(s1: str, s2: str) -> float:
    if HAS_RAPIDFUZZ:
        return fuzz.ratio(s1, s2)
    else:
        return difflib.SequenceMatcher(None, s1, s2).ratio() * 100.0


def parse_arguments():
    parser = argparse.ArgumentParser(description="Generate UDL file from Array List and FC Extract.")
    parser.add_argument("-AL", "--array_list", required=True, help="Path to Array List CSV file")
    parser.add_argument("-FCEBBL", "--fc_extract", required=True, help="Path to FC Extraction CSV file")
    parser.add_argument("-filename", default="UDL_AI.csv", help="Output UDL CSV file name (default: UDL_AI.csv)")
    parser.add_argument("-out", "--output_dir", required=True, help="Output directory path")
    parser.add_argument("-L2PFF", default="BP_WBP_MEM", help="Header columns to combine for L2P ID (default: BP_WBP_MEM)")
    parser.add_argument("-RTL_Header", default="RTL", help="Header name for RTL path column in Array List (default: RTL)")
    parser.add_argument("-EBB_Header", default="EBB", help="Header name for EBB column in Array List (default: EBB)")
    parser.add_argument("-suffix", default="", help="Suffix to append to generated auxiliary output files (e.g. '_AI')")
    return parser.parse_args()


def main():
    args = parse_arguments()

    os.makedirs(args.output_dir, exist_ok=True)
    logger = setup_logger(args.output_dir, suffix=args.suffix)

    user = os.environ.get("USER") or os.environ.get("USERNAME") or "user"
    logger.info(f"{user} invoked UDL_Generation")
    logger.info(f"Command used: {' '.join(sys.argv)}")
    logger.info(f"RapidFuzz Available: {HAS_RAPIDFUZZ}")

    logger.info(f"Reading RTL file : {args.array_list}")
    if not os.path.exists(args.array_list):
        logger.error(f"Array list file not found: {args.array_list}")
        sys.exit(1)

    al_rows = []
    with open(args.array_list, mode="r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            al_rows.append(row)

    logger.info("Checking for duplicated RTL rows")
    logger.info(f"Checking for duplicated RTL path ({args.RTL_Header})")
    rtl_seen = set()
    dup_rtl_count = 0
    for r in al_rows:
        rtl = r.get(args.RTL_Header, "")
        if rtl in rtl_seen:
            dup_rtl_count += 1
        rtl_seen.add(rtl)
    logger.info(f"{dup_rtl_count} duplicate signal")

    logger.info(f"Reading FC EBB list : {args.fc_extract}")
    if not os.path.exists(args.fc_extract):
        logger.error(f"FC EBB extract file not found: {args.fc_extract}")
        sys.exit(1)

    fc_rows = []
    with open(args.fc_extract, mode="r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            fc_rows.append(row)

    logger.info("Checking for duplicated FC EBB list rows")
    fc_seen = set()
    dup_fc_count = 0
    for r in fc_rows:
        path = r.get("FC EBB Path", "")
        if path in fc_seen:
            dup_fc_count += 1
        fc_seen.add(path)
    logger.info(f"{dup_fc_count} duplicate signal")

    logger.info(f"# of Array list data  : {len(al_rows)}")
    logger.info(f"# of FC EBB list data : {len(fc_rows)}")

    if al_rows and all(row.get("l2r_file") for row in al_rows):
        by_path = {}
        for row in fc_rows:
            path = row["FC EBB Path"]
            if path in by_path and by_path[path] != row:
                raise ValueError(f"Conflicting FC placements: {path}")
            by_path[path] = row
        output = []
        seen = set()
        for row in al_rows:
            path = row["fc_ebb_path"]
            if path in seen:
                raise ValueError(f"Duplicate mapping physical path: {path}")
            seen.add(path)
            physical = by_path.get(path)
            if physical is None or physical["EBB"] != row[args.EBB_Header]:
                raise ValueError(f"No exact FC/EBB match: {path}")
            memory_id = "_".join(row[token] for token in args.L2PFF.split("_"))
            output.append([memory_id, path, physical["EBB"], physical["ORIGIN_FC-X"],
                           physical["ORIGIN_FC-Y"], physical["ORIENTATION"]])
        target = os.path.join(args.output_dir, args.filename)
        with open(target + ".partial", "w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows(output)
        os.replace(target + ".partial", target)
        logger.info(f"Exact L2R-backed FC matches: {len(output)}; no fuzzy matching used")
        return

    al_ebbs = set(r.get(args.EBB_Header, "") for r in al_rows)
    fc_ebbs = set(r.get("EBB", "") for r in fc_rows)

    logger.info(f"Array List ebb header found : {args.EBB_Header}")
    logger.info("EBB quantity check between Avalon Extraction and array list")

    ebb_mapping = {}
    for ebb in al_ebbs:
        if ebb in fc_ebbs:
            ebb_mapping[ebb] = ebb
        else:
            logger.warning(f"EBB '{ebb}' in Array List not found in FC Extract!")

    logger.info(f"AL to Avalon Extraction EBB mapping table: {ebb_mapping}")

    mapping_filename = f"AL_to_AE_ebb_mapping_table{args.suffix}.csv"
    mapping_table_path = os.path.join(args.output_dir, mapping_filename)
    with open(mapping_table_path, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Array List EBB", "Avalon Extraction EBB"])
        for k, v in sorted(ebb_mapping.items()):
            writer.writerow([k, v])

    id_tokens = [tok.strip() for tok in args.L2PFF.split("_") if tok.strip()]

    matched_results = []
    scores = []
    used_fc_indices = set()

    for al_idx, al_row in enumerate(al_rows):
        rtl_path = al_row.get(args.RTL_Header, "")
        al_ebb = al_row.get(args.EBB_Header, "")

        id_parts = [al_row.get(tok, "") for tok in id_tokens]
        row_id = "_".join(id_parts)

        clean_rtl = clean_path_for_matching(rtl_path)

        best_score = -1.0
        best_fc_idx = None
        best_fc_row = None

        for fc_idx, fc_row in enumerate(fc_rows):
            if fc_idx in used_fc_indices:
                continue
            if fc_row.get("EBB", "") != ebb_mapping.get(al_ebb, al_ebb):
                continue

            fc_path = fc_row.get("FC EBB Path", "")
            clean_fc = clean_path_for_matching(fc_path)

            score = calculate_similarity(clean_rtl, clean_fc)
            if score > best_score:
                best_score = score
                best_fc_idx = fc_idx
                best_fc_row = fc_row

        if best_fc_row is not None:
            used_fc_indices.add(best_fc_idx)
            matched_fc_path = best_fc_row.get("FC EBB Path", "")
            logger.info(f"Matching RTL : {rtl_path}")
            logger.info(f"1 matches found: {matched_fc_path}")
            logger.info(f"Matching % : {best_score}")

            scores.append(best_score)
            matched_results.append({
                "id": row_id,
                "fc_ebb_path": matched_fc_path,
                "ebb": best_fc_row.get("EBB", ""),
                "x": best_fc_row.get("ORIGIN_FC-X", ""),
                "y": best_fc_row.get("ORIGIN_FC-Y", ""),
                "orientation": best_fc_row.get("ORIENTATION", ""),
                "score": best_score,
                "al_row": al_row
            })
        else:
            logger.error(f"No match found for RTL : {rtl_path}")

    logger.info("Matching Completed")

    if scores:
        sorted_scores = sorted(scores)
        n = len(sorted_scores)
        q1 = sorted_scores[int(n * 0.25)]
        q3 = sorted_scores[int(n * 0.75)]
        logger.info("Outliers Check.")
        logger.info(f"Q1 : {q1}")
        logger.info(f"Q3 : {q3}")

    output_udl_file = os.path.join(args.output_dir, args.filename)
    with open(output_udl_file, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        for res in matched_results:
            writer.writerow([
                res["id"],
                res["fc_ebb_path"],
                res["ebb"],
                res["x"],
                res["y"],
                res["orientation"]
            ])

    logger.info("UDL Generation Completed !")
    logger.info(f"User Defined List                       : {os.path.abspath(output_udl_file)}")
    logger.info(f"Array List to Avalon Extraction EBB mapping table : {os.path.abspath(mapping_table_path)}")


if __name__ == "__main__":
    main()
