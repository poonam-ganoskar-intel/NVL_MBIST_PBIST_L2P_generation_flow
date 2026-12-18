---
name: udl-to-l2p
description: Generate the physical L2P map files for each MBIST EBB from its UDL, bitmap, and L2R CSVs, saved per EBB under l2p with a generation summary. Use after fc-to-udl when the L2R CSVs are available. Step 5 (last) of the EBB flow.
---

# UDL to L2P (step 5)

Places every logical bit of each memory instance at its physical coordinate using the UDL origin and orientation, the bitmap, and the L2R rows. Previous skill: `fc-to-udl`.

Script: [udl_to_l2p.py](../../../scripts/udl_to_l2p.py), which runs [generate_l2p.py](../../../scripts/generate_l2p.py). The folder layout is described in `ebb-query-net`.

## Inputs

- SRAM: use `-kind sram -bitmapextension map` with the flat L2R-backed `rtl_to_ebb_array_list` outputs. The generator selects the exact recorded L2R file and physical prefix, never the first WBP/MEM filename. SRAM `.map` bounding boxes are converted to cell centers (user-approved convention); full internal bitmap/L2R target paths must match. Every recorded L2R row must map, duplicate bits and unsupported orientations fail, and files are published only after validation. Multiple physical macros in one memory are aggregated into `<BP>_<WBP>_<MEM>_AI.txt`, with per-instance coverage in the generation summary. This is coverage validation, not golden/silicon signoff.
- `udl/<EBB>/UDL_AI.csv` from step 4.
- Bitmaps in `-bitmap_path`, as `<EBB>.bitmap` (or `<EBB>/<EBB>.bitmap`). Other extensions (for example `.map`) need `-bitmapextension` and a bitmap format the script can read; check this before using a new format.
- L2R CSVs in `<root>/l2r` (columns `Bank,Row,Col,Bit,SchematicPath`). If `<root>/l2r/<EBB>/` exists it is used for that EBB. If `l2r` is empty the script stops; ask the user for the files.
- `-kind ccf` also reads `rtl_to_ebb_array_list/<EBB>/*_rtl_path.csv` (passed as `-rtl_map`) and writes maps named `<memory_id>.txt` (`-suffix=`); add `-sort_rows` to write each instance in `Bank,Row,Col,Bit` order. `-kind uncore` matches the L2R file by the WBP and MEM tokens of the memory ID and writes `<memory_id>_AI.txt`.

## Procedure

Run from the repository root:

```powershell
python .\scripts\udl_to_l2p.py -bitmap_path <bitmap folder> -kind <ccf|uncore> [-ebb <EBB> ...]
```

- For uncore, the L2R folder given to the generator must hold only that EBB's own L2R files: the full folder can select another EBB's file and map 0 bits (reported as `Failed`). Put each EBB's files in `l2r/<EBB>/`.
- CCF uses physical-path matching because the reference MEM labels differ from the L2R labels. It normalizes the outer tag/CBO/data replica names to the local L2R template, keeps the inner half/array/way/bank indices, and groups interleaved L2R rows. Repeated UDL memory IDs get deterministic `_INST0001` suffixes without changing the UDL. Output is written atomically; unmapped or duplicate logical targets make generation fail; bitmap-only cells are reported in `UnusedBitmapBits` and never get invented logical addresses. For paired CV/STMAP arrays both companion L2R slices must be mapped.
- Rerunning an EBB overwrites its `l2p/<EBB>` folder.

When it finishes, tell the user the result per EBB (statuses) and the next step: review anything not `Generated`, then hand over `l2p/<EBB>`. Do not compare with the tool's results unless the user asks for it.

When every EBB is `Generated`, the script also prints and saves the flow summary (`<root>/flow_summary.md`): the number of EBBs, then a table with the instances found, FC extract rows, array list rows, UDL rows, and L2P files for each EBB, then a table of the time taken by each step (query net, FC extract, array list, UDL, L2P) and the total. Show this table to the user. Each step appends its time to `<root>/flow_timing.csv`; a fresh `ebb_query_net.py` run (without `-reuse_work`) clears it, and steps run before the timing existed show `not recorded`.

## Outputs

- `l2p/<EBB>/<memory_id>[_AI].txt`: one map per memory (CCF: per base memory ID, with physical-instance rows aggregated).
- `l2p/<EBB>/summary_and_log/`: the run log and `l2p_generation_summary_<timestamp>.csv`, one row per UDL instance with status, FC path, matched L2R instance and file, bitmap, origin, rotation, and bit counts. Any status other than `Generated` needs review.
- CCF also writes `l2p/<EBB>/l2p_generation_check_status.csv`: source L2R, mapped logical bits, and bitmap-only cells per instance.
- `<root>/flow_summary.md` and `<root>/flow_timing.csv`: the per-EBB counts and per-step times of the whole flow.

## Validation

SRAM accepts both 8-column bitmaps and 10-column bitmaps with extra way/address fields. In both documented formats, the last two columns are the RTL bit-cell path and bounding box; use their midpoint, not the extra logical fields, for physical coordinates.

1. Summary rows equal the UDL instance count and every row is `Generated`.
2. The log has no `ERROR` or traceback entries and no `.partial` files remain.
3. For CCF, coverage rows equal the UDL physical-instance count and the log ends with `All ... CCF memory instances generated`.

Verified: Uncore and CCF L2P files are byte-identical to the tool's for the existing datasets, and the new per-EBB layout reproduced the existing Uncore RTL map, UDL, and L2P files exactly for `itn2prfsupnl1rh1wh256x80bha04`.

## Temporary files

CCF generation uses `ccf_l2p_*` directories under `$env:TEMP` for spooling and removes them after a successful run. After an interrupted run, remove only matching directories created after that run began, and never while a generation script is active. Preserve all generated L2P, UDL, mapping, summary, and log files.
