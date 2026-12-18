#!/usr/bin/env python3
"""Derive the Atom CMA UDL from FC extract + PBIST L2R templates (no ARW UDL exists for CMA).

Matches every FC-extracted CMA instance to its L2R cluster (per-core or per-module template
paths under system/smca/cpu0/...), derives IDs m<module>c<core>_<unit>_<l2r-stem> (bus
memories: m<module>_<unit>_<l2r-stem>), and writes:
  udl/<EBB>/<EBB>_udl_AI.csv          ID, FC path, EBB, x, y, orientation
  udl/cma_udl_mapping.csv             l2r_file, cluster, id, fc_path, ebb, module, ctx
  udl/cma_udl_unmatched.csv           FC instances with no matching L2R cluster

Matching: stage 1 longest canonical suffix (separators ./_ stripped); stage 2 ordered
index-signature per (ctx, kind) for physical/RTL name divergence (l2datas0m vs l2[0],
RTL-only generate blocks). Module map: m0=slice0/asl m1=slice0/asr m2=slice1/asl m3=slice1/asr.
"""

import argparse
import csv
import glob
import os
import re
import sys
import time
from collections import Counter, defaultdict

from atom_data import custom_cma_input_root, default_atom_collateral_root, default_atom_root

ROOT = default_atom_root("atom_cma")
COLLATERAL_ROOT = default_atom_collateral_root("atom_cma")

CTX_RE = re.compile(r"sfc_atomslice(\d)/par_(asl|asr)/atom[lr]_wrap/atom[lr]/(c\d|bus)")
MOD = {("0", "asl"): 0, ("0", "asr"): 1, ("1", "asl"): 2, ("1", "asr"): 3}
CLU_RE = re.compile(r"^(.*?/cma/(?:[^/]+/sram_hip|mem\w*(?:\[\d+\])?(?:/mem(?:\[\d+\])?)?))(?=/|$)")
SKM_RE = re.compile(r"^(\w+?)s(\d+)mp?$")
IDX_RE = re.compile(r"\[(\d+)\]")


def canon(text):
    return re.sub(r"[._/]", "", text)


def fc_kind(path):
    """Kind key of an FC instance: names (indices stripped) from the segment holding .cma. onward."""
    seg = path.split("/")[-1]
    return re.sub(r"\[\d+\]", "", canon(seg.split(".cma.")[0].split(".")[-1] + "cma" + seg.split(".cma.")[1]))


def clu_kind(cluster):
    segs = cluster.split("/")
    cma = segs.index("cma")
    return re.sub(r"\[\d+\]", "", canon("".join(segs[cma - 1:])))


IDX_WAY_RE = re.compile(r"\[(\d+)\]|way(\d+)")


def signature(text):
    """Ordered index tuple: bracket indices, way<N> numbers, and s<K>m wrapper indices."""
    idx = []
    prev_skm = None
    for seg in re.split(r"[/.]", text):
        sk = SKM_RE.match(seg)
        if sk and not IDX_RE.search(seg):
            if (sk.group(1), sk.group(2)) != prev_skm:
                idx.append(int(sk.group(2)))
            prev_skm = (sk.group(1), sk.group(2))
            continue
        prev_skm = None
        idx.extend(int(m.group(1) or m.group(2)) for m in IDX_WAY_RE.finditer(seg))
    return tuple(idx)


def fc_signature(path):
    m = CTX_RE.search(path)
    return signature(path[m.end():])


def reduce_sigs(sigs):
    """Drop constant dims, then dims duplicating an earlier dim; returns reduced tuples."""
    if not sigs:
        return sigs
    width = len(sigs[0])
    if any(len(s) != width for s in sigs):
        return None
    keep = [d for d in range(width) if len({s[d] for s in sigs}) > 1]
    cols = {}
    final = []
    for d in keep:
        col = tuple(s[d] for s in sigs)
        if col not in cols:
            cols[col] = d
            final.append(d)
    return [tuple(s[d] for d in final) for s in sigs]


def main():
    parser = argparse.ArgumentParser(description="Derive Atom CMA UDL mapping")
    parser.add_argument("-root", default=ROOT, help=f"CMA flow root (default: {ROOT})")
    parser.add_argument("-l2r_dir", help="L2R directory (custom root: sibling atom_rf/l2r or legacy atom_ebb/l2r)")
    parser.add_argument("-ebb", nargs="+", help="CMA bitmap/EBB names to derive")
    args = parser.parse_args()
    root = os.path.abspath(args.root)
    selected_ebbs = set(args.ebb or [])
    input_root = COLLATERAL_ROOT if root == os.path.abspath(ROOT) else custom_cma_input_root(root)
    l2r_dir = os.path.abspath(args.l2r_dir or os.path.join(input_root, "l2r"))
    t0 = time.time()
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    fc = []  # dict per instance
    for f in sorted(glob.glob(os.path.join(root, "fc_extract", "*", "*_fc_extract.csv"))):
        with open(f, newline="", encoding="utf-8-sig") as h:
            for row in csv.DictReader(h):
                p = row["FC EBB Path"].strip()
                ebb = row["EBB"].strip()
                if selected_ebbs and ebb not in selected_ebbs:
                    continue
                m = CTX_RE.search(p)
                way = re.search(r"way(\d+)", p)
                fc.append(dict(path=p, canon=canon(p), ebb=ebb,
                               x=row["ORIGIN_FC-X"], y=row["ORIGIN_FC-Y"], o=row["ORIENTATION"],
                               mod=MOD[(m.group(1), m.group(2))], core=m.group(3),
                               kind=fc_kind(p), sig=fc_signature(p), match=[],
                               way=way.group(1) if way else None))
    print(f"FC instances: {len(fc)}")
    missing_ebbs = selected_ebbs - {entry["ebb"] for entry in fc}
    if missing_ebbs:
        raise SystemExit(f"No FC extract rows found for selected CMA bitmap(s): {', '.join(sorted(missing_ebbs))}")

    assigned = defaultdict(list)  # fc index -> [(stem, cluster)]
    report = []
    for f in sorted(glob.glob(os.path.join(l2r_dir, "*.csv"))):
        stem = os.path.basename(f)[:-4]
        clusters = []
        seen = set()
        with open(f, newline="", encoding="utf-8-sig") as h:
            r = csv.reader(h)
            next(r)
            for row in r:
                if not row or len(row) < 2:
                    continue
                m = CLU_RE.match(row[-1].strip())
                if m and m.group(1) not in seen:
                    seen.add(m.group(1))
                    clusters.append(m.group(1))
        if not clusters:
            continue

        # stage 1 per cluster: longest canonical suffix, then substring with a short
        # letters-only physical tail (e.g. RTL cma/mem1 vs physical cma.mem1.mem)
        file_hits = {}
        used = set()
        pending = []
        for clu in clusters:
            segs = clu.split("/")
            found = []
            for k in range(len(segs), 0, -1):
                suf = canon("/".join(segs[-k:]))
                found = [i for i, e in enumerate(fc) if e["canon"].endswith(suf)]
                if found:
                    break
            if not found:
                for k in range(len(segs), 0, -1):
                    suf = canon("/".join(segs[-k:]))
                    found = [i for i, e in enumerate(fc)
                             if (pos := e["canon"].rfind(suf)) >= 0
                             and re.fullmatch(r"[a-z]{1,10}", e["canon"][pos + len(suf):])]
                    if found:
                        break
            per_ctx = Counter((fc[i]["mod"], fc[i]["core"]) for i in found)
            if found and max(per_ctx.values()) == 1 and not used & set(found):
                file_hits[clu] = found
                used.update(found)
            else:
                pending.append(clu)

        # stage 2 for leftover clusters: reduced index-signature per (kind, way, ctx)
        fail = []
        if pending:
            by_kind = defaultdict(list)
            for clu in pending:
                way = re.search(r"way(\d+)", clu)
                by_kind[(clu_kind(clu), way.group(1) if way else None)].append(clu)
            for (kind, way), clus in by_kind.items():
                cand = [i for i, e in enumerate(fc) if e["kind"] == kind and i not in used
                        and e["way"] == way]
                if not cand and way is not None:
                    cand = [i for i, e in enumerate(fc) if e["kind"] == kind and i not in used
                            and e["way"] is None]
                if not cand:
                    fail.append(f"kind {kind[:40]}/way{way}: no FC")
                    continue
                red = reduce_sigs([signature(c) for c in clus])
                if red is None or len(set(red)) != len(clus):
                    fail.append(f"kind {kind[:40]}/way{way}: cluster signatures not unique")
                    continue
                clu_by_sig = dict(zip(red, clus))
                by_ctx = defaultdict(list)
                for i in cand:
                    by_ctx[(fc[i]["mod"], fc[i]["core"])].append(i)
                for ctx, idxs in by_ctx.items():
                    fred = reduce_sigs([fc[i]["sig"] for i in idxs])
                    if fred is None or len(set(fred)) != len(idxs):
                        fail.append(f"kind {kind[:40]}/way{way} ctx {ctx}: FC signatures not unique")
                        continue
                    fc_by_sig = dict(zip(fred, idxs))
                    if not set(clu_by_sig) <= set(fc_by_sig):
                        fail.append(f"kind {kind[:40]}/way{way} ctx {ctx}: cluster sigs not covered by FC sigs")
                        continue
                    for s, clu in clu_by_sig.items():
                        i = fc_by_sig[s]
                        file_hits.setdefault(clu, []).append(i)
                        used.add(i)

        for clu, found in file_hits.items():
            for i in found:
                assigned[i].append((stem, clu))
        method = "suffix" if not pending else "suffix+signature"
        if fail:
            method += "; " + " | ".join(fail[:3])
        report.append((stem, len(clusters), sum(len(v) for v in file_hits.values()), method))

    print(f"\n{'l2r file':<30}{'clusters':>9}{'assigned':>9}  method")
    for r in sorted(report):
        print(f"{r[0]:<30}{r[1]:>9}{r[2]:>9}  {r[3]}")

    # derive IDs and write UDL
    os.makedirs(os.path.join(root, "udl"), exist_ok=True)
    unit_cache = {}
    for f in glob.glob(os.path.join(l2r_dir, "*.csv")):
        stem = os.path.basename(f)[:-4]
        with open(f, newline="", encoding="utf-8-sig") as h:
            r = csv.reader(h)
            next(r)
            for row in r:
                if row and len(row) >= 2:
                    segs = row[-1].split("/")
                    if "core[0]" in segs:
                        unit_cache[stem] = re.sub(r"\[\d+\]", "", segs[segs.index("core[0]") + 1])
                    elif "bus" in segs:
                        unit_cache[stem] = re.sub(r"\[\d+\]", "", segs[segs.index("bus") + 1])
                    break

    rows_by_ebb = defaultdict(list)
    mapping = []
    multi = 0
    for i, e in enumerate(fc):
        files = assigned.get(i)
        if not files:
            continue
        stems = sorted({s for s, _ in files})
        if len(stems) > 1:
            multi += 1
        stem = stems[0]
        unit = unit_cache.get(stem, "x")
        gid = (f"m{e['mod']}_{unit}_{stem}" if e["core"] == "bus"
               else f"m{e['mod']}{e['core']}_{unit}_{stem}")
        rows_by_ebb[e["ebb"]].append([gid, e["path"], e["ebb"], e["x"], e["y"], e["o"]])
        for s, clu in files:
            mapping.append([s, clu, gid, e["path"], e["ebb"], e["mod"], e["core"]])

    total = 0
    for ebb, rows in sorted(rows_by_ebb.items()):
        rows.sort(key=lambda r: (r[0], r[1]))
        out = os.path.join(root, "udl", ebb)
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, f"{ebb}_udl_AI.csv"), "w", newline="", encoding="utf-8") as h:
            csv.writer(h).writerows(rows)
        total += len(rows)
    with open(os.path.join(root, "udl", "cma_udl_mapping.csv"), "w", newline="", encoding="utf-8") as h:
        w = csv.writer(h)
        w.writerow(["l2r_file", "cluster", "id", "fc_path", "ebb", "module", "ctx"])
        w.writerows(sorted(mapping))
    unmatched = [fc[i] for i in range(len(fc)) if i not in assigned]
    with open(os.path.join(root, "udl", "cma_udl_unmatched.csv"), "w", newline="", encoding="utf-8") as h:
        w = csv.writer(h)
        w.writerow(["fc_path", "ebb", "module", "ctx"])
        w.writerows([u["path"], u["ebb"], u["mod"], u["core"]] for u in unmatched)

    print(f"\nUDL rows: {total}; instances in 2+ l2r files: {multi}; unmatched: {len(unmatched)}")
    print("unmatched by EBB:", dict(Counter(u["ebb"] for u in unmatched)))
    minutes = (time.time() - t0) / 60
    runtime_dir = os.path.join(root, "runtime")
    os.makedirs(runtime_dir, exist_ok=True)
    with open(os.path.join(runtime_dir, "flow_timing.csv"), "a", newline="", encoding="utf-8") as h:
        csv.writer(h).writerow(["udl", started, f"{minutes:.3f}", len(rows_by_ebb), "ok" if not unmatched or len(unmatched) <= 24 else "check"])


if __name__ == "__main__":
    main()
