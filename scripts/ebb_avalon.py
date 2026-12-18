#!/usr/bin/env python3
"""
Engine for the ebb-query-net and ebb-fc-extract skills (use ebb_query_net.py and ebb_fc_extract.py).

Drives KTMask on a live Avalon MaskView session (over SSH + wash) to
  1. run_query_net : find every instance of each EBB cell and list the mapped nets inside its bounding box.
  2. suggest_keywords: show which FC-extract keywords occur in those nets.
  3. run_fc_extract: cut each net name at a keyword to get the FC EBB path, and write origin + orientation per instance.

Results go to <root>/query_net/<EBB> and <root>/fc_extract/<EBB>, where <root> is the folder that holds the shared bitmap path.
Python standard library only; run on Windows with OpenSSH.
"""

import argparse
import csv
import getpass
import itertools
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation

DEFAULT_HOST = "plxc25107.pdx.intel.com"
DEFAULT_GROUPS = "fibgroup mfa hswfafi intelall"
DEFAULT_AVALON_SOURCE = "/p/hdk/cad/Synopsys_CadNav/latest_Avalon/Avalon.cshrc"
KEYWORD_SETS = {
    "EBB": ["imemcore", "ibank", "ibit", "iway", "itwo", "ibyte"],
    "CMA": ["imemcore", "ibank"],
}
# Combinations seen in the tool's query-net summaries; anything else is rejected rather than guessed.
ORIENTATION = {
    ("0", "MNONE"): "ROT_0_REF_0",
    ("0", "MX"): "ROT_0_REF_X",
    ("180", "MNONE"): "ROT_180_REF_0",
    ("180", "MX"): "ROT_180_REF_X",
}
SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\-]+$")
SAFE_PATH = re.compile(r"^/[A-Za-z0-9_.\-/]+$")
BANNER = re.compile(r"^\*|security monitoring|vulnerabilities|Use of this")
QUERY_NET_COLUMNS = (
    "EBB", "Total bit count", "Pre-Process QueryNet file", "Post-Process QueryNet file", "Cell Path", "CCx", "CCy",
    "Rotation", "Mirror", "Cell Height", "Cell Width", "COx", "COy", "Rows", "Columns", "ORIENTATION", "num_of_l2p",
    "single_ebb_cell_width", "single_ebb_cell_height", "bottom-leftX", "bottom-leftY", "bottom-rightX",
    "bottom-rightY", "top-leftX", "top-leftY", "top-rightX", "top-rightY",
)
FC_COLUMNS = ("FC EBB Path", "EBB", "ORIGIN_FC-X", "ORIGIN_FC-Y", "ORIENTATION")


def setup_logger(folder, name):
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter(
        "%(asctime)s   %(name)-25s %(funcName)-25s %(levelname)-10s %(message)s", datefmt="%m/%d/%y %H:%M:%S")
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    logger.addHandler(console)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"avalon_FC_Extraction_wrapper_{time.strftime('%Y%m%d%H%M%S')}.log")
    handler = logging.FileHandler(path, mode="w", encoding="utf-8")
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return logger, path


def fmt(value):
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def to_nfs(path):
    """Map a Windows path on a mapped NFS drive to its /nfs/... path on the Avalon host."""
    real = os.path.realpath(path)
    match = re.match(r"^\\\\[^\\]+\\nfs\\(.*)$", real, re.IGNORECASE)
    if not match:
        raise ValueError(f"{path} does not resolve to an NFS share (got {real})")
    return "/nfs/" + match.group(1).replace("\\", "/")


def write_lf(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


class Session:
    """SSH access to the Avalon host plus the live MaskView environment."""

    def __init__(self, args, logger):
        self.args = args
        self.logger = logger
        self.display = None
        self.cam_ccm_id = None

    def ssh(self, remote_command, timeout):
        command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
                   "-i", self.args.key, "-l", self.args.user, self.args.host, remote_command]
        result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout)
        lines = [line for line in (result.stdout + result.stderr).splitlines() if line and not BANNER.search(line)]
        return result.returncode, lines

    def preflight(self):
        pid = str(self.args.maskview_pid)
        code, lines = self.ssh(
            f"tr '\\0' '\\n' </proc/{pid}/environ | grep -E '^(DISPLAY|CAM_CCM_ID|USER)='", 60)
        env = dict(line.split("=", 1) for line in lines if "=" in line)
        if code != 0 or not {"DISPLAY", "CAM_CCM_ID", "USER"} <= set(env):
            raise RuntimeError(f"Cannot read MaskView PID {pid} on {self.args.host}: {' | '.join(lines)[:300]}")
        if env["USER"].lower() != self.args.user.lower():
            raise RuntimeError(f"PID {pid} belongs to {env['USER']}, not {self.args.user}; refusing to attach")
        self.display, self.cam_ccm_id = env["DISPLAY"], env["CAM_CCM_ID"]
        self.logger.info(f"MaskView PID {pid} on {self.args.host}: DISPLAY={self.display} CAM_CCM_ID={self.cam_ccm_id}")

    def csh_header(self, status_log):
        return (
            "#!/bin/csh -f\n"
            f"source {self.args.avalon_source_file} >>& /dev/null\n"
            f"setenv CAM_CCM_ID {self.cam_ccm_id}\n"
            f"setenv DISPLAY {self.display}\n"
            f"set dp = {self.args.dp}\n"
            f'echo "start `date`" >! {status_log}\n'
        )

    def run_script(self, script_path, label):
        # -X form: wash -c drops arguments under csh.
        remote = (f"timeout {self.args.limit} wash -n {self.args.groups} -X csh -f {to_nfs(script_path)} < /dev/null")
        self.logger.info(f"Running Command : wash -n {self.args.groups} -X csh -f {to_nfs(script_path)}  ({label})")
        code, lines = self.ssh(remote, self.args.limit + 120)
        if code != 0:
            self.logger.error(f"{label} exited with {code}: {' | '.join(lines)[:300]}")
        return code


def parse_cells(path, scale):
    cells = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("=") or line.startswith("Cell Name"):
                continue
            part = [item.strip() for item in line.rstrip("\n").split("\t")]
            if len(part) < 8:
                continue
            cx, cy = [int(v) / scale for v in part[2].split(",")]
            ox, oy = [int(v) / scale for v in part[7].split(",")]
            cells.append({"path": part[1], "cx": cx, "cy": cy, "rotation": str(int(float(part[3]))),
                          "mirror": part[4] or "MNONE", "height": int(part[5]) / scale,
                          "width": int(part[6]) / scale, "ox": ox, "oy": oy})
    return cells


def cell_geometry(cell):
    width, height = (cell["height"], cell["width"]) if cell["rotation"] in ("90", "270") else (cell["width"], cell["height"])
    x1, y1 = cell["cx"] - width / 2, cell["cy"] - height / 2
    return x1, y1, x1 + width, y1 + height


def unique_query_cells(cells, logger):
    groups = {}
    for cell in cells:
        geometry = tuple(cell[k] for k in ("cx", "cy", "rotation", "mirror", "height", "width", "ox", "oy"))
        groups.setdefault(geometry, []).append(cell)
    kept = set()
    for group in groups.values():
        paths = {cell["path"].rstrip("/") for cell in group}
        parents = set()
        for path in paths:
            ancestor = path.rsplit("/", 1)[0]
            while ancestor:
                if ancestor in paths:
                    parents.add(ancestor)
                ancestor = ancestor.rsplit("/", 1)[0]
        kept.update(id(cell) for cell in group if cell["path"].rstrip("/") not in parents)
    result = [cell for cell in cells if id(cell) in kept]
    logger.info(f"Query cells: {len(cells)} candidates, {len(result)} retained; "
                f"{len(cells) - len(result)} redundant parent wrapper(s) skipped")
    return result


def unique_fc_rows(rows, logger):
    result, seen = [], {}
    for row in rows:
        path, ebb, ox, oy, orientation = row
        try:
            origin = (Decimal(ox), Decimal(oy))
        except InvalidOperation as exc:
            logger.error(f"Invalid FC origin for {ebb} {path}: {ox}, {oy}")
            raise ValueError(f"Invalid FC origin for {ebb} {path}") from exc
        if not all(value.is_finite() for value in origin):
            logger.error(f"Non-finite FC origin for {ebb} {path}: {ox}, {oy}")
            raise ValueError(f"Non-finite FC origin for {ebb} {path}")
        key, geometry = (ebb, path), (*origin, orientation)
        if key in seen:
            if seen[key] != geometry:
                logger.error(f"Conflicting FC origins/orientations for {ebb} {path}: "
                             f"{seen[key]} versus {geometry}")
                raise ValueError(f"Conflicting FC origins/orientations for {ebb} {path}")
            continue
        seen[key] = geometry
        result.append(row)
    logger.info(f"FC rows: {len(rows)} observations, {len(result)} unique physical instances; "
                f"{len(rows) - len(result)} duplicate observation(s) removed")
    return result


def write_fc_rows(path, rows):
    folder = os.path.dirname(path)
    fd, temporary = tempfile.mkstemp(prefix=".fc_extract_", suffix=".csv", dir=folder)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(FC_COLUMNS)
            writer.writerows(rows)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def orientation_of(cell):
    key = (cell["rotation"], cell["mirror"])
    if key not in ORIENTATION:
        raise ValueError(f"Unknown rotation/mirror {key} for {cell['path']}; add it to ORIENTATION after checking")
    return ORIENTATION[key]


def paths(args):
    return os.path.join(args.root, "query_net"), os.path.join(args.root, "fc_extract")


def cells_file(qn_dir, ebb):
    return os.path.join(qn_dir, ebb, f"{ebb}_cells.csv")


# Same filtering as convert_cell: strip, drop empty/digit-only lines, count and drop unmapped layout: nets.
CONVERT_AWK = (
    'BEGIN { print "raw_net" }\n'
    '{ gsub(/^[ \\t\\r]+|[ \\t\\r]+$/, "") }\n'
    '$0 == "" || $0 ~ /^[0-9]+$/ { next }\n'
    '/^layout:/ { d++; next }\n'
    '{ n++; print }\n'
    'END { print tag, n + 0, d + 0 >> cnt; close(cnt) }\n'
)


def convert_on_host(session, logger, work, qn_dir, todo):
    """Run the conversion next to the data on the Avalon host; returns {(ebb, cell): (mapped, dropped)}."""
    awk, counts = os.path.join(work, "convert.awk"), os.path.join(work, "counts.txt")
    write_lf(awk, CONVERT_AWK)
    if os.path.exists(counts):
        os.remove(counts)
    lines = [session.csh_header(to_nfs(os.path.join(work, "convert_status.log")))]
    for ebb, index, _, out, _ in todo:
        pre = os.path.join(qn_dir, ebb, f"raw_{ebb}_cell{index}.csv")
        lines.append(f'awk -v tag="{ebb} {index}" -v cnt={to_nfs(counts)} -f {to_nfs(awk)} {to_nfs(work)}/{out} > {to_nfs(pre)}\n')
    script = os.path.join(work, "convert.csh")
    write_lf(script, "".join(lines))
    session.run_script(script, "convert query net output")
    result = {}
    for _ in range(30):  # SMB attribute cache can delay visibility of host-written files
        if os.path.isfile(counts):
            break
        time.sleep(2)
    if os.path.isfile(counts):
        for line in open(counts, encoding="utf-8"):
            parts = line.split()
            if len(parts) == 4:
                result[(parts[0], int(parts[1]))] = (int(parts[2]), int(parts[3]))
    logger.info(f"Converted {len(result)} of {len(todo)} KTMask outputs on the host")
    return result


def convert_cell(raw, pre):
    """Keep the mapped nets of one KTMask output; retries transient SMB errors and writes the file atomically."""
    for attempt in range(4):
        try:
            kept, dropped = [], 0
            with open(raw, encoding="utf-8", errors="replace") as source:
                for line in source:
                    line = line.strip()
                    if not line or line.isdigit():
                        continue
                    if line.startswith("layout:"):
                        dropped += 1
                    else:
                        kept.append(line)
            with open(pre + ".tmp", "w", encoding="utf-8", newline="\n") as target:
                target.write("raw_net\n" + "".join(net + "\n" for net in kept))
            os.replace(pre + ".tmp", pre)
            return len(kept), dropped
        except OSError:
            if attempt == 3:
                raise
            time.sleep(5)


def run_query_net(args, ebbs):
    qn_dir, _ = paths(args)
    logger, log_path = setup_logger(qn_dir, "avalon_fc_extraction")
    start = time.time()
    logger.info(f"{args.user} invoked avalon_fc_extraction (query_net)")
    logger.info(f"Command used: {' '.join(sys.argv)}")
    session = Session(args, logger)
    session.preflight()
    work = os.path.join(qn_dir, "_work")
    if args.reuse_work and os.path.isfile(os.path.join(work, "resolution.txt")):
        logger.info(f"Reusing KTMask output in {work} (-reuse_work); no Avalon commands are run")
    else:
        args.reuse_work = False
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
    status = os.path.join(work, "cellsearch_status.log")
    lines = [session.csh_header(to_nfs(status)), "KTMask SetOption -showInstArray Yes >>& /dev/null\n",
             f"KTMask -DataPath $dp GetOption -resolution >! {to_nfs(work)}/resolution.txt\n"]
    for ebb in ebbs:
        if not args.reuse_work:
            logger.info(f"Running command : KTMask -DataPath {args.dp} CellSearch \"**{ebb}\"")
        lines.append(f'KTMask -DataPath $dp CellSearch "**{ebb}" -Outfile {to_nfs(work)}/cellFound_{ebb}.txt >>& /dev/null\n')
        lines.append(f'echo "{ebb} exit=$status" >> {to_nfs(status)}\n')
    script = os.path.join(work, "cellsearch.csh")
    write_lf(script, "".join(lines))
    if not args.reuse_work:
        session.run_script(script, "cell search")
    try:
        scale = 1.0 / float(open(os.path.join(work, "resolution.txt")).read().split()[0])
    except (OSError, ValueError, IndexError):
        raise RuntimeError("Could not read the layout resolution (GetOption -resolution)")
    logger.info(f"Layout resolution scale: {scale:g} database units per um")

    found = {}
    for ebb in ebbs:
        file = os.path.join(work, f"cellFound_{ebb}.txt")
        cells = parse_cells(file, scale) if os.path.isfile(file) else []
        if not cells:
            logger.error(f"No cell found for {ebb}")
            continue
        for index, cell in enumerate(cells):
            # Preserve raw KTMask output indices when resuming pre-filter query jobs.
            cell["query_index"] = index
        found[ebb] = unique_query_cells(cells, logger)
        logger.info(f"{ebb}: {len(found[ebb])} query instance(s) retained")

    qn_status = to_nfs(os.path.join(work, "querynet_status.log"))
    lines = [session.csh_header(qn_status)]
    jobs = []
    for ebb, cells in found.items():
        os.makedirs(os.path.join(qn_dir, ebb), exist_ok=True)
        for cell in cells:
            index = cell["query_index"]
            x1, y1, x2, y2 = cell_geometry(cell)
            out = f"ktmask_{ebb}_cell{index}.txt"
            area = f"{fmt(x1)} {fmt(y1)} {fmt(x2)} {fmt(y2)}"
            if not args.reuse_work:
                logger.info(f"Running command : KTMask -DataPath {args.dp} QueryNet -area {area} -Layer {args.layer}")
            lines.append(f"KTMask -DataPath $dp QueryNet -area {area} -Layer {args.layer} >! {to_nfs(work)}/{out}\n")
            lines.append(f'echo "{ebb} cell{index} exit=$status" >> {qn_status}\n')
            jobs.append((ebb, index, cell, out, (x1, y1, x2, y2)))
    script = os.path.join(work, "querynet.csh")
    write_lf(script, "".join(lines))
    if not args.reuse_work:
        session.run_script(script, "query net")

    summary = []
    todo = []
    for job in jobs:
        if os.path.isfile(os.path.join(work, job[3])):
            todo.append(job)
        else:
            logger.error(f"QueryNet produced no output for {job[0]} cell {job[1]}")

    def convert(job):
        ebb, index, _, out, _ = job
        return convert_cell(os.path.join(work, out), os.path.join(qn_dir, ebb, f"raw_{ebb}_cell{index}.csv"))

    converted = {}
    if args.local_convert:
        with ThreadPoolExecutor(args.workers) as pool:
            for job, result in zip(todo, pool.map(convert, todo)):
                converted[(job[0], job[1])] = result
    else:
        converted = convert_on_host(session, logger, work, qn_dir, todo)
    for ebb, index, cell, out, (x1, y1, x2, y2) in todo:
        if (ebb, index) not in converted:
            logger.error(f"No converted result for {ebb} cell {index}")
            continue
        total, dropped = converted[(ebb, index)]
        pre = os.path.join(qn_dir, ebb, f"raw_{ebb}_cell{index}.csv")
        logger.info(f"QueryNet Result for cell {index} saved to {os.path.basename(pre)} ({total} mapped nets, {dropped} unmapped dropped)")
        if total == 0:
            logger.warning(f"No mapped nets for {ebb} cell {index}; check the layer ({args.layer}) and that the netlist is mapped in the session")
        summary.append((ebb, total, to_nfs(pre), "", cell["path"], fmt(cell["cx"]), fmt(cell["cy"]), cell["rotation"],
                        cell["mirror"], fmt(cell["height"]), fmt(cell["width"]), fmt(cell["ox"]), fmt(cell["oy"]), 1, 1,
                        orientation_of(cell), 1, fmt(x2 - x1), fmt(y2 - y1), fmt(x1), fmt(y1), fmt(x2), fmt(y1),
                        fmt(x1), fmt(y2), fmt(x2), fmt(y2)))
    for ebb, cells in found.items():
        with open(cells_file(qn_dir, ebb), "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(("cell", "path", "cx", "cy", "rotation", "mirror", "height", "width", "ox", "oy", "orientation"))
            for cell in cells:
                index = cell["query_index"]
                writer.writerow((index, cell["path"], fmt(cell["cx"]), fmt(cell["cy"]), cell["rotation"], cell["mirror"],
                                 fmt(cell["height"]), fmt(cell["width"]), fmt(cell["ox"]), fmt(cell["oy"]), orientation_of(cell)))
    for ebb in found:
        summary_path = os.path.join(qn_dir, ebb, f"{ebb}_query_net_summary.csv")
        with open(summary_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(QUERY_NET_COLUMNS)
            writer.writerows(row for row in summary if row[0] == ebb)
        logger.info(f"Summary file : {summary_path}")
    if not args.keep_temp:
        shutil.rmtree(work, ignore_errors=True)
        logger.info(f"Removed {work} to save disk space.")
    missing = [ebb for ebb in ebbs if ebb not in found]
    logger.info(f"Net Extraction Completed. EBBs done: {len(found)}/{len(ebbs)}" + (f"; failed: {', '.join(missing)}" if missing else ""))
    logger.info(f"Time taken   : {(time.time() - start) / 60:.2f} minutes")
    return 1 if missing else 0


def iter_nets(qn_dir, ebb):
    """Yield (cell_row, nets) one cell at a time from the saved query-net files."""
    with open(cells_file(qn_dir, ebb), newline="", encoding="utf-8") as handle:
        cells = list(csv.DictReader(handle))
    for cell in cells:
        path = os.path.join(qn_dir, ebb, f"raw_{ebb}_cell{cell['cell']}.csv")
        for attempt in range(6):  # network shares can fail transiently (ENOENT/EINVAL) under load
            try:
                with open(path, encoding="utf-8") as handle:
                    nets = [line.strip() for line in handle][1:]
                break
            except OSError:
                if attempt == 5:
                    raise
                time.sleep(5 * (attempt + 1))
        yield cell, [net for net in nets if net]


def keywords_of(args):
    words = [w for w in (args.keyword or "").split(",") if w] or KEYWORD_SETS[args.keyword_set]
    for word in words:
        if not SAFE_NAME.match(word):
            raise ValueError(f"Unsafe keyword: {word}")
    return words


def require_query_net(args, ebbs):
    qn_dir, _ = paths(args)
    missing = [ebb for ebb in ebbs if not os.path.isfile(cells_file(qn_dir, ebb))]
    if missing:
        raise RuntimeError(f"No query net results in {qn_dir} for: {', '.join(missing)}. Run the ebb-query-net skill first.")


def suggest_keywords(args, ebbs):
    """Count keyword hits in the first instance of each EBB; returns {ebb: {...}} and logs the table."""
    require_query_net(args, ebbs)
    qn_dir, _ = paths(args)
    logger, _ = setup_logger(qn_dir, "avalon_keyword_suggest")
    presets = sorted({w for words in KEYWORD_SETS.values() for w in words} | {"mem_dut"})
    result = {}
    for ebb in ebbs:
        for cell, nets in itertools.islice(iter_nets(qn_dir, ebb), 1):
            hits, sample = {}, {}
            for word in presets:
                match = [m.group(1) for m in (re.match(r"^(\S+?)[|/]" + word, n) for n in nets) if m]
                hits[word] = len(match)
                if match:
                    sample[word] = match[0]
            logger.info(f"{ebb} (cell {cell['cell']}, {len(nets)} nets) preset keyword hits: "
                        + ", ".join(f"{w}={c}" for w, c in hits.items()))
            full = [w for w in presets if nets and hits[w] == len(nets)]
            # The tool cuts at the first keyword, so the shortest FC path among full-coverage keywords is the usual choice.
            best = min(full, key=lambda w: len(sample[w])) if full else ""
            tokens = []
            if not best:
                counts = Counter(token for net in nets for token in set(re.sub(r"\[\d+\]", "", net).split("/")) if token)
                tokens = counts.most_common(15)
                logger.warning("No preset keyword covers every net; most common path elements: "
                               + ", ".join(f"{t}({c})" for t, c in tokens))
            result[ebb] = {"nets": len(nets), "hits": hits, "sample": sample, "suggested": best, "tokens": tokens}
    return result


# Same match as the local regex ^(\S+?)[|/](?:keywords): leftmost [|/]keyword, non-empty prefix without whitespace.
FC_AWK = (
    'BEGIN { re = "[|/](" kw ")" }\n'
    'FNR == 1 { next }\n'
    '$0 == "" { next }\n'
    '{ n++; if (match($0, re) && RSTART > 1) { p = substr($0, 1, RSTART - 1); if (p !~ /[ \\t]/) { m++; u[p] = 1 } } }\n'
    'END { print "C", ebb, cell, n + 0, m + 0 >> out; for (p in u) print "P", ebb, cell, p >> out; close(out) }\n'
)


def host_matches(args, logger, qn_dir, fc_dir, ebbs, words):
    """Match the keywords next to the data on the Avalon host; returns {(ebb, cell): (nets, matched, unique paths)}."""
    session = Session(args, logger)
    session.preflight()
    work = os.path.join(fc_dir, "_work")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    awk, out = os.path.join(work, "fc.awk"), os.path.join(work, "matches.txt")
    write_lf(awk, FC_AWK)
    lines = [session.csh_header(to_nfs(os.path.join(work, "fc_status.log")))]
    total = 0
    for ebb in ebbs:
        with open(cells_file(qn_dir, ebb), newline="", encoding="utf-8") as handle:
            cells = list(csv.DictReader(handle))
        for cell in cells:
            raw = os.path.join(qn_dir, ebb, f"raw_{ebb}_cell{cell['cell']}.csv")
            lines.append(f'awk -v ebb={ebb} -v cell={cell["cell"]} -v kw="{"|".join(words)}" -v out={to_nfs(out)} '
                         f'-f {to_nfs(awk)} {to_nfs(raw)}\n')
            total += 1
    script = os.path.join(work, "fc.csh")
    write_lf(script, "".join(lines))
    session.run_script(script, "match keyword on query net output")
    for _ in range(30):  # SMB attribute cache can delay visibility of host-written files
        if os.path.isfile(out):
            break
        time.sleep(2)
    counts, paths_found = {}, {}
    if os.path.isfile(out):
        for line in open(out, encoding="utf-8"):
            part = line.rstrip("\n").split(" ", 4)
            if part[0] == "C" and len(part) == 5:
                counts[(part[1], int(part[2]))] = (int(part[3]), int(part[4]))
            elif part[0] == "P" and len(part) == 4:
                paths_found.setdefault((part[1], int(part[2])), set()).add(part[3])
    logger.info(f"Matched {len(counts)} of {total} query net files on the host")
    if len(counts) != total:
        raise RuntimeError("Host keyword matching did not finish for every cell; rerun with -local_fc")
    shutil.rmtree(work, ignore_errors=True)
    return {key: (value[0], value[1], sorted(paths_found.get(key, ()))) for key, value in counts.items()}


def local_results(args, qn_dir, fc_dir, ebb, regex):
    """Yield (cell, nets, matched, unique paths) reading each query net file over the share."""
    for cell, nets in iter_nets(qn_dir, ebb):
        matches = [(net, m.group(1)) for net, m in ((n, regex.match(n)) for n in nets) if m]
        if not args.no_post_files:
            with open(os.path.join(fc_dir, ebb, f"{ebb}_cell{cell['cell']}.csv"), "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(("raw_net", "fc_ebb_path"))
                writer.writerows(matches)
        yield cell, len(nets), len(matches), sorted({path for _, path in matches})


def host_results(qn_dir, ebb, found):
    with open(cells_file(qn_dir, ebb), newline="", encoding="utf-8") as handle:
        for cell in csv.DictReader(handle):
            nets, matched, unique = found[(ebb, int(cell["cell"]))]
            yield cell, nets, matched, unique


def run_fc_extract(args, ebbs):
    require_query_net(args, ebbs)
    qn_dir, fc_dir = paths(args)
    logger, log_path = setup_logger(fc_dir, "avalon_fc_extraction")
    start = time.time()
    logger.info(f"{args.user} invoked avalon_fc_extraction (fc_extract)")
    logger.info(f"Command used: {' '.join(sys.argv)}")
    words = keywords_of(args)
    regex = re.compile(r"^(\S+?)[|/](?:" + "|".join(words) + ")")
    logger.info(f"Current regex use : {regex.pattern}")
    host = args.no_post_files and not args.local_fc
    found = host_matches(args, logger, qn_dir, fc_dir, ebbs, words) if host else None
    combined, summary = [], []
    for ebb in ebbs:
        if not args.no_post_files:
            os.makedirs(os.path.join(fc_dir, ebb), exist_ok=True)
        for cell, nets, matched, unique in (host_results(qn_dir, ebb, found) if host else local_results(args, qn_dir, fc_dir, ebb, regex)):
            post = os.path.join(fc_dir, ebb, f"{ebb}_cell{cell['cell']}.csv")
            status = "OK"
            if not matched:
                status = "NoMatch"
                logger.warning(f"{ebb} cell {cell['cell']}: Total bit(s) found : 0 (check keyword against the Query_net raw file)")
            elif len(unique) > 1:
                status = "MultiplePaths"
                logger.warning(f"{ebb} cell {cell['cell']}: {len(unique)} different FC EBB paths matched; all are written, review them")
            logger.info(f"{ebb} cell {cell['cell']}: {matched} net(s) matched, {len(unique)} FC EBB path(s)")
            for path in unique:
                combined.append((path, ebb, cell["ox"], cell["oy"], cell["orientation"]))
            summary.append((ebb, cell["cell"], cell["path"], ",".join(words), nets, matched, len(unique), status,
                            "" if args.no_post_files else to_nfs(post)))
    combined = unique_fc_rows(combined, logger)
    for ebb in ebbs:
        os.makedirs(os.path.join(fc_dir, ebb), exist_ok=True)
        out_csv = os.path.join(fc_dir, ebb, f"{ebb}_fc_extract.csv")
        write_fc_rows(out_csv, [row for row in combined if row[1] == ebb])
        summary_csv = os.path.join(fc_dir, ebb, f"{ebb}_fc_extract_summary.csv")
        with open(summary_csv, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(("EBB", "Cell", "Cell Path", "Keyword(s)", "Mapped nets", "Matched nets", "FC EBB paths", "Status", "Post-Process file"))
            writer.writerows(row for row in summary if row[0] == ebb)
        logger.info(f"FC extract file : {out_csv}")
        logger.info(f"Summary file : {summary_csv}")
    bad = [row for row in summary if row[7] != "OK"]
    logger.info("FC extraction completed" + (f" with {len(bad)} cell(s) needing review" if bad else ""))
    logger.info(f"Time taken   : {(time.time() - start) / 60:.2f} minutes")
    return 1 if bad else 0


def add_avalon_args(parser):
    parser.add_argument("-dp", required=True, help="Avalon layout datapath (/nfs/... on the host)")
    parser.add_argument("-maskview_pid", type=int, required=True, help="PID of your running MaskView on -host")
    parser.add_argument("-host", default=DEFAULT_HOST)
    parser.add_argument("-key", default=os.path.expanduser(r"~\.ssh\id_plxcag2221_Avalon"))
    parser.add_argument("-user", default=getpass.getuser())
    parser.add_argument("-groups", default=DEFAULT_GROUPS)
    parser.add_argument("-avalon_source_file", default=DEFAULT_AVALON_SOURCE)
    parser.add_argument("-limit", type=int, default=14400, help="Seconds allowed per remote script")


def check_avalon_args(parser, args):
    for name, value in (("-dp", args.dp), ("-avalon_source_file", args.avalon_source_file)):
        if not SAFE_PATH.match(value):
            parser.error(f"{name} has unsupported characters")
    if not re.match(r"^[A-Za-z0-9 ]+$", args.groups) or not SAFE_NAME.match(getattr(args, "layer", "M3")):
        parser.error("-groups or -layer has unsupported characters")
