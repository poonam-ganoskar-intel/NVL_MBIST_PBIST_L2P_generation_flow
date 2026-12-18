#!/usr/bin/env python3
"""Generate per-bitmap RTL-to-EBB path CSVs from FC, DFT, and RAM reference data."""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


PRF_PLACEHOLDERS = {
    "itn2prfsupnl1rh1wh512x64bha04": "llc_lru_placeholder_INTP",
    "itn2prfsupnl1rh1wh512x64bwe8ha04": "llc_stmap_cv_placeholder_INTP",
    "itn2prfsupnl1rh1wh512x80bwe8ha04": "llc_stmap_cv_wide_placeholder_INTP",
}
PSR_DATA_EBB = "itn2psrshd2ph0eh4096x136m4k2f2tnr2wolbfha04"
PSR_TAG_EBB = "itn2psrshd2ph0ol1024x142m2k1f2tnb1r2wolbfha04"

CCF_COLUMNS = [
    "Array name",
    "BP",
    "WBP",
    "MEM",
    "RTL",
    "EBB",
    "reference_ram_name",
    "reference_icl_instance",
    "fc_ebb_path",
]
UNCORE_COLUMNS = ["Array name", "BP", "WBP", "MEM", "RTL", "EBB"]
SRAM_COLUMNS = CCF_COLUMNS + ["l2r_file", "l2r_step", "reference_step", "l2r_instance", "l2r_rows"]
REPORT_COLUMNS = [
    "EBB",
    "Bitmap",
    "OutputFile",
    "SourceFile",
    "RTLPathEntries",
    "BlankRTLPaths",
    "FCExtractRows",
    "UniqueFCInstanceMatches",
    "MissingRTLRows",
    "MissingFCExtractRows",
    "UnresolvedRTLToFCPaths",
    "MissingData",
]


@dataclass(frozen=True)
class DftContext:
    bp: str
    wbp: str
    mem: str


class MappingError(Exception):
    """Raised when a path cannot be mapped without ambiguity."""


def normalize(value: str) -> str:
    """Normalize bracketed indices and hierarchy separators for exact comparisons."""
    value = value.lower()
    value = re.sub(r"^tb_top\.cdie\.", "", value)
    value = re.sub(r"^/nvlcdie_816_n2p(?:_bllc)?pkg/cdie/", "", value)
    value = re.sub(r"\[(\d+)\]", r"\1", value)
    return re.sub(r"[^a-z0-9]", "", value)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def read_bitmap(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def parse_dft_summary(path: Path) -> dict[str, DftContext]:
    contexts: dict[str, DftContext] = {}
    bp = wbp = mem = ""
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = re.search(r"\bBap\(([^)]+)\)", line)
        if match:
            bp, wbp, mem = match.group(1), "", ""
            continue
        match = re.search(r"\bController\(([^)]+)\)", line)
        if match:
            wbp, mem = match.group(1), ""
            continue
        match = re.search(r"\bMemCollar\(([^)]+)\)", line)
        if match:
            mem = match.group(1)
            continue
        match = re.search(r"ICL_Instance_name\s*:\s*(.*);", line)
        if match:
            contexts[match.group(1).strip()] = DftContext(bp, wbp, mem)
    if not contexts:
        raise MappingError(f"No ICL instances found in DFT summary: {path}")
    return contexts


def index_references(
    references: Iterable[dict[str, str]],
) -> tuple[dict[str, list[dict[str, str]]], dict[str, list[dict[str, str]]], dict[str, list[dict[str, str]]]]:
    by_instance: dict[str, list[dict[str, str]]] = defaultdict(list)
    by_ip_name: dict[str, list[dict[str, str]]] = defaultdict(list)
    by_ip: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in references:
        by_instance[f"{row['ip_instance']}|{row['ModuleName']}|{row['RAM Name']}"].append(row)
        by_ip_name[f"{row['IP']}|{row['ModuleName']}|{row['RAM Name']}"].append(row)
        by_ip[row["IP"]].append(row)
    return by_instance, by_ip_name, by_ip


def reference_identity(row: dict[str, str]) -> tuple[str, ...]:
    return (
        row.get("ip_instance", ""),
        row.get("full_controller_instance", ""),
        row.get("MemInstance", ""),
        row.get("RAM Name", ""),
        row.get("ModuleName", ""),
    )


def resolve_reference(
    row: dict[str, str], contexts: dict[str, DftContext]
) -> tuple[str, DftContext, DftContext]:
    """Return the exact DFT MEM ICL and both its controller/MEM contexts."""
    prefix = row["ip_instance"].rstrip(".") + "."
    ram_name = normalize(row["RAM Name"])
    candidates = []
    for path, mem_context in contexts.items():
        if mem_context.mem != row["MemInstance"] or mem_context.wbp != row["IP BistPort"]:
            continue
        if not path.startswith(prefix) or not path.endswith("_interface_inst"):
            continue
        suffix = path[len(prefix) : -len("_interface_inst")]
        if normalize(suffix) == ram_name:
            candidates.append(path)
    candidates = sorted(set(candidates))
    if len(candidates) != 1:
        raise MappingError(
            f"Reference {row['IP']} {row['MemInstance']} {row['RAM Name']} "
            f"has {len(candidates)} matching DFT MEM interfaces"
        )
    icl_path = candidates[0]
    mem_context = contexts[icl_path]
    controller_context = contexts.get(row["full_controller_instance"])
    if controller_context is None:
        raise MappingError(f"DFT controller missing: {row['full_controller_instance']}")
    if (
        controller_context.bp != mem_context.bp
        or controller_context.wbp != mem_context.wbp
        or mem_context.mem != row["MemInstance"]
    ):
        raise MappingError(f"DFT controller/MEM context mismatch at {icl_path}")
    return icl_path, controller_context, mem_context


def get_single_reference(
    candidates: Iterable[dict[str, str]], contexts: dict[str, DftContext]
) -> tuple[dict[str, str], str, DftContext, DftContext]:
    resolved: dict[tuple[str, ...], tuple[dict[str, str], str, DftContext, DftContext]] = {}
    for row in candidates:
        try:
            icl_path, controller_context, mem_context = resolve_reference(row, contexts)
        except MappingError:
            continue
        resolved[reference_identity(row)] = (row, icl_path, controller_context, mem_context)
    if len(resolved) != 1:
        raise MappingError(f"Expected one DFT/RAM reference MEM, found {len(resolved)}")
    return next(iter(resolved.values()))


def fc_parts(fc_path: str) -> list[str]:
    parts = [part for part in fc_path.strip("/").split("/") if part]
    if len(parts) < 5 or parts[0] not in {"nvlcdie_816_n2ppkg", "nvlcdie_816_n2p_bllcpkg"} or parts[1] != "cdie":
        raise MappingError(f"Unexpected FC EBB path: {fc_path}")
    return parts


def physical_rtl(parent_parts: list[str], rtl_leaf: str) -> str:
    return "tb_top.cdie." + ".".join(parent_parts) + "." + rtl_leaf


def find_fc_match(rtl_path: str, fc_by_normalized_path: dict[str, list[dict[str, str]]]) -> dict[str, str]:
    matches = fc_by_normalized_path.get(normalize(rtl_path), [])
    if len(matches) != 1:
        raise MappingError(f"RTL path has {len(matches)} FC path matches: {rtl_path}")
    return matches[0]


def build_ccf_row(
    ebb: str,
    fc: dict[str, str],
    references_by_instance: dict[str, list[dict[str, str]]],
    references_by_ip_name: dict[str, list[dict[str, str]]],
    contexts: dict[str, DftContext],
) -> dict[str, str]:
    parts = fc_parts(fc["FC EBB Path"])
    leaf = parts[-1] if ebb in PRF_PLACEHOLDERS else parts[-3]
    candidates: list[dict[str, str]] = []

    if ebb in PRF_PLACEHOLDERS:
        if leaf.startswith("cblrumh"):
            match = re.fullmatch(
                r"(cblrumh\d+top)_lru_array_(\d+)_lru_way_(\d+)_"
                r"lrubnk_wrapper_regular_llc_hip_lrubnk_rf_hip",
                leaf,
            )
            if not match:
                raise MappingError(f"Unexpected PRF LRU FC leaf: {leaf}")
            child = parts[4]
            parent = parts[2:5]
            rtl_leaf = (
                f"{match.group(1)}.lru_array[{match.group(2)}].lru_way[{match.group(3)}]."
                "lrubnk_wrapper.regular_llc_hip.lrubnk.rf_hip"
            )
        else:
            child = parts[4]
            if child in {"llctagEven", "llctagOdd"}:
                child = "cbob" + child.removeprefix("llctag")
            elif child == "llctag4":
                child = "cbob4"
            elif child == "llctag5":
                child = "cbob5"
            parent = parts[2:6]
            if ebb == "itn2prfsupnl1rh1wh512x64bwe8ha04":
                match = re.fullmatch(
                    r"stmap_array_(\d+)_stmap_way_(\d+)_stmapbnk_wrapper_"
                    r"regular_llc_hip_stmapbnk_rf_hip",
                    leaf,
                )
                if not match:
                    raise MappingError(f"Unexpected stmap FC leaf: {leaf}")
                rtl_leaf = (
                    f"stmap_array[{match.group(1)}].stmap_way[{match.group(2)}]."
                    "stmapbnk_wrapper.regular_llc_hip.stmapbnk.rf_hip"
                )
            else:
                match = re.fullmatch(
                    r"cv_array_(\d+)_cv_way_(\d+)_cvbnk_wrapper_"
                    r"regular_llc_hip_cvbnk_rf_hip",
                    leaf,
                )
                if not match:
                    raise MappingError(f"Unexpected CV FC leaf: {leaf}")
                rtl_leaf = (
                    f"cv_array[{match.group(1)}].cv_way[{match.group(2)}]."
                    "cvbnk_wrapper.regular_llc_hip.cvbnk.rf_hip"
                )
        ip = parts[2] + "_" + parts[3]
        prefix = f"{ip}.{child}.llc_mbist_wrap_rf_mbist_wrap"
        placeholder = PRF_PLACEHOLDERS[ebb]
        ref_key = f"{prefix}|llc_rf_ext_mbist|{placeholder}"
        candidates = references_by_instance.get(ref_key, [])

    elif ebb == PSR_DATA_EBB:
        match = re.fullmatch(
            r"datbnk_way_(\d+)_datbnk_part_(\d+)_lldatbnk_wrapper", leaf
        )
        if not match:
            raise MappingError(f"Unexpected PSR data FC leaf: {leaf}")
        way, part = int(match.group(1)), int(match.group(2))
        rtl_leaf = (
            f"datbnk_way[{way}].datbnk_part[{part}].lldatbnk_wrapper."
            "lldatbnk.sram_hip"
        )
        parent = parts[2:6]
        if parts[2].startswith("sfc_atomslice"):
            channel_match = re.match(r"llcdatac([45])h[01]$", parts[4])
            if not channel_match:
                raise MappingError(f"Unexpected AtomSlice data hierarchy: {fc['FC EBB Path']}")
            ref_prefix = (
                f"{parts[2]}_par_cbopairas.cbob{channel_match.group(1)}."
                "llc_mbist_wrap_sram_mbist_wrap"
            )
            candidates = references_by_instance.get(
                f"{ref_prefix}|llc_sram_ext_mbist|llc_data_placeholder_INTP", []
            )
        else:
            channel_match = re.match(r"llcdatac([0-3])h[01]$", parts[4])
            if not channel_match:
                raise MappingError(f"Unexpected BCSlice data hierarchy: {fc['FC EBB Path']}")
            controller_index = int(channel_match.group(1)) // 2
            mem_index = part * 2 + (way % 2)
            ref_name = f"mlc_data_dfx_wrapper_placeholder_INTP_{mem_index}"
            ip = parts[2] + "_" + parts[3]
            key = f"{ip}|mlc_sram_n2_ext_mbist|{ref_name}"
            candidates = [
                row
                for row in references_by_ip_name.get(key, [])
                if re.search(
                    rf"_sram_controller_{controller_index}__",
                    row.get("full_controller_instance", ""),
                )
            ]

    elif ebb == PSR_TAG_EBB:
        match = re.fullmatch(
            r"tag_bnk_(\d+)_tag_set_bnk_(\d+)_tagbank_wrapper", leaf
        )
        if not match:
            raise MappingError(f"Unexpected PSR tag FC leaf: {leaf}")
        bank, tag_set = int(match.group(1)), int(match.group(2))
        rtl_leaf = (
            f"tag_bnk[{bank}].tag_set_bnk[{tag_set}].tagbank_wrapper."
            "regular_llc_hip_tagbank.sram_hip"
        )
        parent = parts[2:6]
        child = parts[4]
        if child in {"llctagEven", "llctagOdd"}:
            parity = "bsl" if child == "llctagEven" else "bsr"
            ip = parts[2] + "_par_" + parity
            half_match = re.fullmatch(r"llctaghalf([01])", parts[5])
            if not half_match:
                raise MappingError(f"Unexpected tag half hierarchy: {fc['FC EBB Path']}")
            mem_index = int(half_match.group(1)) * 16 + bank * 2 + tag_set
            ref_name = f"mlc_tag_dfx_wrapper_placeholder_INTP_{mem_index}"
            candidates = references_by_ip_name.get(
                f"{ip}|mlc_rfs_n2_mbist|{ref_name}", []
            )
        else:
            ref_name = (
                "llc_tag_placeholder_INTP"
                if tag_set == 0
                else "llc_tag_wide_placeholder_INTP"
            )
            child = "cbob4" if child == "llctag4" else "cbob5"
            ip = parts[2] + "_" + parts[3]
            prefix = f"{ip}.{child}.llc_mbist_wrap_sram_mbist_wrap"
            candidates = references_by_instance.get(
                f"{prefix}|llc_sram_ext_mbist|{ref_name}", []
            )
    else:
        raise MappingError(f"No CCF allocation rule for EBB {ebb}")

    reference, icl_path, controller_context, mem_context = get_single_reference(
        candidates, contexts
    )
    rtl_path = physical_rtl(parent, rtl_leaf)
    matched_fc = find_fc_match(rtl_path, {normalize(fc["FC EBB Path"]): [fc]})
    if matched_fc["EBB"] != ebb:
        raise MappingError(f"FC EBB mismatch for {rtl_path}")
    return {
        "Array name": reference["ModuleName"],
        "BP": controller_context.bp,
        "WBP": controller_context.wbp,
        "MEM": mem_context.mem,
        "RTL": rtl_path,
        "EBB": ebb,
        "reference_ram_name": reference["RAM Name"],
        "reference_icl_instance": icl_path,
        "fc_ebb_path": fc["FC EBB Path"],
    }


def build_uncore_row(
    ebb: str,
    fc: dict[str, str],
    references_by_ip: dict[str, list[dict[str, str]]],
    contexts: dict[str, DftContext],
) -> dict[str, str]:
    parts = fc_parts(fc["FC EBB Path"])
    fc_name = normalize(fc["FC EBB Path"])
    possible_ips = {parts[2], f"{parts[2]}_{parts[3]}"}
    candidate_references = {
        reference_identity(row): row
        for ip in possible_ips
        for row in references_by_ip.get(ip, [])
    }
    candidates = [
        reference for reference in candidate_references.values()
        if len(normalize(reference.get("RAM Name", ""))) >= 10
        and normalize(reference["RAM Name"]) in fc_name
    ]
    if not candidates:
        raise MappingError(
            f"No exact RAM-name match for FC path {fc['FC EBB Path']}; "
            "placeholder memories require an explicit physical-instance allocation rule"
        )
    reference, icl_path, controller_context, mem_context = get_single_reference(candidates, contexts)
    return {
        "Array name": reference["ModuleName"],
        "BP": controller_context.bp,
        "WBP": mem_context.wbp,
        "MEM": mem_context.mem,
        "RTL": icl_path,
        "EBB": ebb,
    }


def write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def load_sram_l2r(folder: Path) -> dict[str, list[dict[str, str]]]:
    """Index physical macro prefixes, not placeholder names or sampled bit rows."""
    index: dict[str, list[dict[str, str]]] = defaultdict(list)
    pattern = re.compile(
        r"(MLC_SRAM_N2_EXT_MBIST__CONTROLLER([01])|PMUCS_MBIST__WBP0)"
        r"_step(\d+)_(MEM\d+)\.csv"
    )
    for path in sorted(folder.glob("*.csv")):
        match = pattern.fullmatch(path.name)
        if not match:
            continue
        prefixes: Counter[str] = Counter()
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != ["Bank", "Row", "Col", "Bit", "SchematicPath"]:
                raise MappingError(f"Unexpected L2R columns in {path}")
            for row in reader:
                schematic = row["SchematicPath"]
                prefix, separator, _ = schematic.partition(".super_bank_gen[")
                if not separator or not prefix.startswith("nhmpkg.core_top.core.par_"):
                    raise MappingError(f"Unsupported physical macro hierarchy in {path}: {schematic}")
                prefixes[prefix.removeprefix("nhmpkg.core_top.core.")] += 1
        if not prefixes:
            raise MappingError(f"Empty L2R: {path}")
        for prefix, count in prefixes.items():
            index[normalize(prefix)].append({
                "module": "mlc_sram_n2_ext_mbist" if match[2] is not None else "pmucs_mbist",
                "controller": match[2] or "",
                "mem": match[4],
                "step": match[3],
                "prefix": prefix,
                "file": path.name,
                "rows": str(count),
            })
        print(f"L2R indexed: {path.name}: {len(prefixes)} physical macros", flush=True)
    if not index:
        raise MappingError(f"No supported SRAM L2R files in {folder}")
    return index


def build_sram_row(ebb, fc, references_by_ip, contexts, l2r_index):
    parts = fc_parts(fc["FC EBB Path"])
    blocks = [i for i, part in enumerate(parts) if part in {"par_mlc", "par_pm"}]
    if len(blocks) != 1:
        raise MappingError(f"Unsupported SRAM block in {fc['FC EBB Path']}")
    block = blocks[0]
    relative = "/".join(parts[block:])
    evidence = l2r_index.get(normalize(relative), [])
    if len(evidence) != 1:
        raise MappingError(f"Expected one L2R physical allocation for {relative}, found {len(evidence)}")
    source = evidence[0]
    ip = f"{parts[2]}_{parts[3]}"
    candidates = [
        row for row in references_by_ip.get(ip, [])
        if row["ModuleName"] == source["module"]
        and row["MemInstance"] == source["mem"]
        and row["IP BistPort"] == "WBP0"
        and f".{parts[block]}." in row["ip_instance"]
        and (not source["controller"]
             or f"__sram_controller_{source['controller']}__" in row["ip_instance"])
    ]
    reference, icl, controller, mem = get_single_reference(candidates, contexts)
    rtl = physical_rtl(parts[2:block], source["prefix"])
    if normalize(rtl) != normalize(fc["FC EBB Path"]):
        raise MappingError(f"L2R/FC physical hierarchy mismatch: {rtl}")
    return {
        "Array name": reference["ModuleName"], "BP": controller.bp,
        "WBP": mem.wbp, "MEM": mem.mem, "RTL": rtl, "EBB": ebb,
        "reference_ram_name": reference["RAM Name"], "reference_icl_instance": icl,
        "fc_ebb_path": fc["FC EBB Path"], "l2r_file": source["file"],
        "l2r_step": source["step"], "reference_step": reference["Step"],
        "l2r_instance": source["prefix"], "l2r_rows": source["rows"],
    }


def parse_args() -> argparse.Namespace:
    script_root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="Generate per-bitmap RTL path CSVs from FC, DFT, and RAM-reference data."
    )
    parser.add_argument("--root", type=Path, default=script_root, help="Project root folder")
    parser.add_argument("--kind", choices=("ccf", "uncore", "sram"), default=None,
                        help="Mapping category; sram uses physical-instance allocation from L2R")
    parser.add_argument("--l2r-dir", type=Path, help="SRAM L2R inputs (default: ROOT/l2r)")
    parser.add_argument("--ccf-bitmap", type=Path, help="CCF bitmap list (default: ROOT/ccf_bitmap_list.txt)")
    parser.add_argument("--uncore-bitmap", type=Path, help="Uncore bitmap list (default: ROOT/uncore_bitmap_list.txt)")
    parser.add_argument("--fc-dir", type=Path, help="FC extract folder (default: ROOT/FC_extracts)")
    parser.add_argument("--fc-file", type=Path, nargs="*", help="Explicit FC extract CSV files; used instead of --fc-dir")
    parser.add_argument("--dft-summary", type=Path, help="DFT summary file")
    parser.add_argument("--ram-reference", type=Path, help="RAM reference CSV")
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Output folder (default: ROOT/rtl_to_ebb_array_list)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Report matches without writing files")
    args = parser.parse_args()
    args.ccf_bitmap = args.ccf_bitmap or args.root / "ccf_bitmap_list.txt"
    args.uncore_bitmap = args.uncore_bitmap or args.root / "uncore_bitmap_list.txt"
    args.fc_dir = args.fc_dir or args.root / "FC_extracts"
    args.dft_summary = args.dft_summary or args.root / "cdie_816_n2p_reference.dftSummary"
    args.ram_reference = args.ram_reference or args.root / "nvl_816_n2p_r0_ram_list_reference.csv"
    args.output_dir = args.output_dir or args.root / "rtl_to_ebb_array_list"
    args.l2r_dir = args.l2r_dir or args.root / "l2r"
    return args


def main() -> int:
    args = parse_args()
    for required in (args.ccf_bitmap, args.uncore_bitmap, args.dft_summary, args.ram_reference):
        if not required.is_file():
            print(f"ERROR: required input not found: {required}", file=sys.stderr)
            return 2
    if not args.fc_file and not args.fc_dir.is_dir():
        print(f"ERROR: FC extract folder not found: {args.fc_dir}", file=sys.stderr)
        return 2

    ccf_ebbs = read_bitmap(args.ccf_bitmap)
    uncore_ebbs = read_bitmap(args.uncore_bitmap)
    references = read_csv(args.ram_reference)
    contexts = parse_dft_summary(args.dft_summary)
    by_instance, by_ip_name, by_ip = index_references(references)
    l2r_index = load_sram_l2r(args.l2r_dir) if args.kind == "sram" else {}
    fc_files = sorted(args.fc_file) if args.fc_file else sorted(args.fc_dir.glob("*.csv"))
    if not fc_files:
        print(f"ERROR: no FC extract CSV files found in {args.fc_dir}", file=sys.stderr)
        return 2
    fc_by_ebb: dict[str, list[dict[str, str]]] = defaultdict(list)
    fc_sources: dict[str, set[str]] = defaultdict(set)
    for fc_file in fc_files:
        for row in read_csv(fc_file):
            ebb = row.get("EBB", "").strip()
            if ebb:
                fc_by_ebb[ebb].append(row)
                fc_sources[ebb].add(fc_file.name)

    jobs = [(ebb, "CCF") for ebb in ccf_ebbs] + [(ebb, "UNCORE") for ebb in uncore_ebbs]
    reports: list[dict[str, str]] = []
    failures = 0
    for ebb, bitmap in jobs:
        fc_rows = fc_by_ebb.get(ebb, [])
        output_rows: list[dict[str, str]] = []
        errors: list[str] = []
        seen_fc: dict[str, dict[str, str]] = {}
        for fc in fc_rows:
            try:
                if args.kind == "sram":
                    path = fc["FC EBB Path"]
                    if path in seen_fc:
                        if seen_fc[path] != fc:
                            raise MappingError(f"Conflicting FC placements for {path}")
                        continue
                    seen_fc[path] = fc
                    output_rows.append(build_sram_row(ebb, fc, by_ip, contexts, l2r_index))
                elif bitmap == "CCF":
                    output_rows.append(
                        build_ccf_row(ebb, fc, by_instance, by_ip_name, contexts)
                    )
                else:
                    output_rows.append(build_uncore_row(ebb, fc, by_ip, contexts))
            except MappingError as error:
                errors.append(str(error))
        kind_name = args.kind or ("ccf" if bitmap == "CCF" else "uncore")
        if args.kind == "sram":
            output_name = f"{ebb}_sram_rtl_path.csv"
            columns = SRAM_COLUMNS
        elif bitmap == "CCF":
            output_name = f"{ebb}_{kind_name}_rtl_path.csv"
            columns = CCF_COLUMNS
        else:
            output_name = f"{ebb}_{kind_name}_rtl_path.csv"
            columns = UNCORE_COLUMNS
        unique_fc = len({row["fc_ebb_path"] for row in output_rows}) if bitmap == "CCF" or args.kind == "sram" else len(output_rows)
        missing_rtl = len(errors)
        missing_fc = 1 if not fc_rows else 0
        if not fc_rows:
            missing_text = "No FC rows found for bitmap EBB"
        elif errors:
            missing_text = f"{len(errors)} FC paths did not resolve uniquely; first: {errors[0]}"
        else:
            missing_text = "Complete: all FC rows uniquely resolved through DFT/RAM references"
            if args.kind == "sram":
                missing_text = (
                    f"Complete: {unique_fc} unique FC paths verified through L2R and DFT/RAM; "
                    f"{len(fc_rows) - unique_fc} duplicate FC rows removed. "
                    "L2R step retained independently of RAM-reference Step."
                )
        reports.append(
            {
                "EBB": ebb,
                "Bitmap": "SRAM" if args.kind == "sram" else bitmap,
                "OutputFile": output_name,
                "SourceFile": "; ".join(
                    [args.dft_summary.name, args.ram_reference.name]
                    + sorted(fc_sources.get(ebb, set()))
                    + sorted({row["l2r_file"] for row in output_rows if "l2r_file" in row})
                ),
                "RTLPathEntries": str(len(output_rows)),
                "BlankRTLPaths": str(sum(not row.get("RTL") for row in output_rows)),
                "FCExtractRows": str(len(fc_rows)),
                "UniqueFCInstanceMatches": str(unique_fc),
                "MissingRTLRows": str(missing_rtl),
                "MissingFCExtractRows": str(missing_fc),
                "UnresolvedRTLToFCPaths": str(len(errors)),
                "MissingData": missing_text,
            }
        )
        if errors or not fc_rows:
            failures += 1
        if not args.dry_run:
            write_csv(args.output_dir / output_name, columns, output_rows)
        print(
            f"{bitmap:6} {ebb}: {len(output_rows)}/{len(fc_rows)} paths; "
            f"{len(errors)} unresolved"
        )
        if errors:
            print(f"  first unresolved: {errors[0]}", file=sys.stderr)

    if not args.dry_run:
        write_csv(args.output_dir / "rtl_to_ebb_mapping_by_bitmap_status.csv", REPORT_COLUMNS, reports)
        print(f"Wrote path maps and report to {args.output_dir.resolve()}")
    print(f"Bitmaps: {len(jobs)}; unresolved EBBs: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
