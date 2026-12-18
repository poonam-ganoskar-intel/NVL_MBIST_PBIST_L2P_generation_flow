#!/usr/bin/env python3
"""Step 2 of the EBB flow: cut the saved query net at a keyword to get FC EBB paths, origins, and orientations.

Reads <root>/query_net/<EBB>/ and writes <root>/fc_extract/<EBB>/<EBB>_fc_extract.csv plus a per-EBB summary.
Then checks whether the DFT summary and RAM reference needed for the RTL-to-EBB mapping are available.
"""

import argparse
import os
import sys

import ebb_avalon as engine
import ebb_flow as flow


def parse_args():
    parser = argparse.ArgumentParser(description="EBB FC extract from a saved query net")
    flow.add_flow_args(parser)
    engine.add_avalon_args(parser)
    parser.add_argument("-keyword", default="", help="Comma-separated FC keywords; overrides -keyword_set")
    parser.add_argument("-keyword_set", choices=sorted(engine.KEYWORD_SETS), default="EBB")
    parser.add_argument("-post_files", action="store_true",
                        help="Also write fc_extract/<EBB>/<EBB>_cell<N>.csv (every net with its FC path; large; matches on this PC)")
    parser.add_argument("-local_fc", action="store_true", help="Match on this PC instead of the Avalon host (slow over SMB)")
    parser.add_argument("-dft_summary", help="DFT summary for the RTL mapping check (default: *.dftSummary in the flow root)")
    parser.add_argument("-ram_reference", help="RAM reference CSV for the RTL mapping check (default: *ram_list*.csv in the flow root)")
    args = parser.parse_args()
    args.no_post_files = not args.post_files
    engine.check_avalon_args(parser, args)
    return args


@flow.timed("fc_extract")
def main():
    args = flow.resolve_flow(parse_args())
    code = engine.run_fc_extract(args, args.ebbs)
    fc_dir = flow.folder(args, "fc_extract")
    done = [ebb for ebb in args.ebbs if os.path.isfile(os.path.join(fc_dir, ebb, f"{ebb}_fc_extract.csv"))]
    if len(done) != len(args.ebbs):
        print("FC extract did not finish for every EBB; check the log in fc_extract/.")
        sys.exit(code or 1)
    if code:
        print("Some instances need review: open fc_extract/<EBB>/<EBB>_fc_extract_summary.csv and fix the keyword "
              "(NoMatch or MultiplePaths) before using the FC extract.")

    refs = flow.find_references(args.root, args.dft_summary, args.ram_reference)
    missing = [label for label, path in refs.items() if not path]
    print()
    for label, path in refs.items():
        print(f"{label:<18}: {path or 'NOT FOUND'}")
    if missing:
        flow.next_step("provide the references for the RTL-to-EBB mapping",
                       [f"Missing: {', '.join(missing)}. Copy them into {args.root} (or pass -dft_summary / -ram_reference),",
                        "then run ebb_fc_extract.py again or go straight to the mapping step:"])
    command = (f"{flow.script_command('rtl_ebb_mapping.py')} -bitmap_path {args.bitmap_path} -kind <ccf|uncore>"
               f" -ebb {' '.join(args.ebbs)}")
    flow.next_step("run rtl-ebb-mapping (RTL path array list per EBB)",
                   ["Pick -kind for the domain the EBBs belong to (the mapping rules differ for ccf and uncore).", command])
    sys.exit(code)


if __name__ == "__main__":
    main()
