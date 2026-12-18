#!/usr/bin/env python3
"""Step 1 of the EBB flow: Avalon query net for each EBB, then keyword suggestions for the FC extract step.

Writes <root>/query_net/<EBB>/ (raw nets per instance, instance geometry, summary) and creates the other flow folders.
<root> is the parent of the shared -bitmap_path unless -root is given.
"""

import argparse
import os
import sys

import ebb_avalon as engine
import ebb_flow as flow


def parse_args():
    parser = argparse.ArgumentParser(description="EBB query net through KTMask on a live MaskView session")
    flow.add_flow_args(parser)
    engine.add_avalon_args(parser)
    parser.add_argument("-layer", default="M3")
    parser.add_argument("-domain", type=str.lower, choices=flow.DOMAINS,
                        help="Domain of these EBBs; names the list <domain>_ebb.list in the bitmap folder (default: ebb.list)")
    parser.add_argument("-keep_temp", action="store_true", help="Keep query_net/_work (scripts and raw KTMask output)")
    parser.add_argument("-reuse_work", action="store_true",
                        help="Resume from an existing query_net/_work (kept after an interrupted run); runs no Avalon commands")
    parser.add_argument("-workers", type=int, default=3, help="With -local_convert: threads used to convert KTMask output")
    parser.add_argument("-local_convert", action="store_true",
                        help="Convert the KTMask output on this PC instead of on the Avalon host (slow over SMB)")
    args = parser.parse_args()
    engine.check_avalon_args(parser, args)
    return args


@flow.timed("query_net")
def main():
    args = flow.resolve_flow(parse_args(), bitmaps_first=True)
    if not args.reuse_work:
        flow.reset_timing(args.root)
    listed = flow.bitmap_ebbs(args.bitmap_path) or args.ebbs
    print(f"EBB list    : {flow.write_ebb_list(args.bitmap_path, args.domain or '', listed)} ({len(listed)} EBBs)")
    code = engine.run_query_net(args, args.ebbs)
    done = [ebb for ebb in args.ebbs if os.path.isfile(engine.cells_file(engine.paths(args)[0], ebb))]
    if not done:
        print("Query net produced no results; check the log in query_net/ before continuing.")
        sys.exit(code or 1)
    result = engine.suggest_keywords(args, done)

    print()
    print(f"{'EBB':<48}{'nets':>9}  suggested keyword   hits per keyword (first instance)")
    for ebb, info in result.items():
        hits = ", ".join(f"{word}={count}" for word, count in info["hits"].items() if count)
        print(f"{ebb:<48}{info['nets']:>9}  {info['suggested'] or '(none)':<18}  {hits or 'no preset keyword hit'}")
    groups = {}
    for ebb, info in result.items():
        groups.setdefault(info["suggested"], []).append(ebb)
    lines = ["Choose the regex keyword that cuts each net at the FC EBB instance (the first keyword hit ends the path).",
             "The suggestion is the keyword that hits every net and gives the shortest path; confirm it before running."]
    for ebb, info in result.items():
        for word, sample in info["sample"].items():
            lines.append(f"  {ebb}: '{word}' would give FC path {sample}")
        if not info["suggested"]:
            lines.append(f"  {ebb}: no preset keyword covers every net; common path elements: "
                         + ", ".join(f"{t}({c})" for t, c in info["tokens"][:8]))
    for keyword, group in groups.items():
        lines.append("")
        lines.append(f"{flow.script_command('ebb_fc_extract.py')} -bitmap_path {args.bitmap_path} -dp {args.dp} "
                     f"-maskview_pid {args.maskview_pid} -keyword {keyword or '<keyword>'} -ebb {' '.join(group)}")
    flow.next_step("run ebb-fc-extract with the keyword for each EBB", lines)
    sys.exit(code)


if __name__ == "__main__":
    main()
