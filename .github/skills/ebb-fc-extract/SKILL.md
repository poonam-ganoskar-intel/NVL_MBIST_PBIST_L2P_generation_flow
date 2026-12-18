---
name: ebb-fc-extract
description: Cut the saved Avalon query net of each MBIST EBB at a regex keyword to get FC EBB paths, origins, and orientations, save them per EBB under fc_extract, and check whether the DFT summary and RAM reference exist for the RTL-to-EBB mapping. Use after ebb-query-net, when the user has chosen the keyword. Step 2 of the EBB flow.
---

# EBB FC Extract (step 2)

Turns the nets saved by `ebb-query-net` into one FC EBB path per instance, with its origin and orientation. Previous skill: `ebb-query-net`. Next skill: `rtl-ebb-mapping`.

Script: [ebb_fc_extract.py](../../../scripts/ebb_fc_extract.py) (engine: `ebb_avalon.py`). Python standard library only; run on Windows with OpenSSH from the project root. The folder layout is described in `ebb-query-net`.

## Inputs

- `query_net/<EBB>/` from step 1. If it is missing the script stops and tells the user to run `ebb-query-net` first.
- `-bitmap_path`, `-dp`, `-maskview_pid` as in step 1 (the matching runs on the Avalon host, so the MaskView PID is still needed).
- The keyword: `-keyword a,b` (one or more regex keywords), or `-keyword_set EBB` = `imemcore, ibank, ibit, iway, itwo, ibyte` / `CMA` = `imemcore, ibank`. Use the keyword reported at the end of step 1.

## Procedure

1. Confirm the keyword with the user if it was only a suggestion.
2. Run (one run per keyword; use `-ebb` to select the EBBs that share it):

   ```powershell
  python .\scripts\ebb_fc_extract.py `
     -bitmap_path <bitmap folder> -dp <datapath> -maskview_pid <pid> -keyword <keyword> [-ebb <EBB> ...]
   ```

   Each mapped net is cut at the first keyword (regex `^(\S+?)[|/](?:kw1|kw2|...)`, as the tool does) to give the FC EBB path; origin and orientation come from the instance.
3. Review the output. Any instance with status other than `OK` (`NoMatch`, `MultiplePaths`) in the summary needs a different keyword or a manual check before the extract is used.
4. The script then checks for the references the next step needs: a `*.dftSummary` and a `*ram_list*.csv` in the flow root (or `-dft_summary` / `-ram_reference`). Tell the user the result. If either is missing, ask the user to provide it; if both exist, give the `rtl_ebb_mapping.py` command and ask which `-kind` (`ccf` or `uncore`) applies, since the mapping rules differ.

## Outputs

- `fc_extract/<EBB>/<EBB>_fc_extract.csv`: `FC EBB Path, EBB, ORIGIN_FC-X, ORIGIN_FC-Y, ORIENTATION`, one row per instance.
- `fc_extract/<EBB>/<EBB>_fc_extract_summary.csv`: per query cell keyword, net counts, FC paths, status. Legacy parent/child queries can therefore have more summary rows than unique FC instances.
- `fc_extract/<EBB>/<EBB>_cell<N>.csv` only with `-post_files`: every matched net with its FC path. Large EBBs duplicate the raw nets here, and the matching then runs on the PC.
- `fc_extract/avalon_FC_Extraction_wrapper_<timestamp>.log`.

## Speed

With the default settings the keyword matching runs on the Avalon host with awk: CCF PSR (960 instances, about 19 GB of nets) took 9 min, against 24 min on the PC (`-local_fc`), with identical output. Reads of the saved nets are retried on transient share errors.

## Checks

- FC rows are unique by `(EBB, FC EBB Path)`. Repeated observations with the same numeric origin and orientation are removed and counted in the log. Conflicting origins or orientations, and invalid/non-finite origins, stop extraction before any FC CSV is replaced. Different paths at identical coordinates are not merged. This also handles saved SRAM query nets containing both wrapper and macro observations.
- FC CSV replacements are atomic; existing successful extracts are retained if duplicate validation fails.

The FC extract rows matched the tool's exactly on Uncore, and on CCF 1,808 of 1,824 rows matched exactly (the other 16 differed only in number formatting).
