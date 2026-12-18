---
name: rtl-ebb-mapping
description: Build the RTL-to-EBB array list for each MBIST EBB from its FC extract plus the DFT summary and RAM reference, saved per EBB under rtl_to_ebb_array_list. Use after ebb-fc-extract when the DFT summary and RAM reference CSV are available. Step 3 of the EBB flow.
---

# RTL-to-EBB Mapping (step 3)

Resolves each FC EBB path to its RTL path and the BP/WBP/MEM controller context, producing the array list the UDL step needs. Previous skill: `ebb-fc-extract`. Next skill: `fc-to-udl`.

Script: [rtl_ebb_mapping.py](../../../scripts/rtl_ebb_mapping.py), which runs [generate_rtl_paths.py](../../../scripts/generate_rtl_paths.py). The folder layout is described in `ebb-query-net`.

## Inputs

- `fc_extract/<EBB>/<EBB>_fc_extract.csv` from step 2.
- A `*.dftSummary` and a `*ram_list*.csv` (RAM reference) in the flow root, or `-dft_summary` / `-ram_reference`. If either is missing the script stops and says so; ask the user for it.
- `-kind ccf|uncore|sram`: CCF retains its existing allocation rules; uncore requires exact RAM-name matching. SRAM uses `l2r/` (or `-l2r_dir`) to establish physical-instance allocation for INTP placeholders, not CCF allocation rules. Supported SRAM L2R families are `MLC_SRAM_N2_EXT_MBIST__CONTROLLER0/1` and `PMUCS_MBIST__WBP0`. All rows are scanned; each FC macro must have exactly one L2R file/physical-prefix match. Filename controller/MEM identity selects the same module, partition and controller in the RAM reference, then the DFT controller/MEM context must resolve uniquely. Shared keywords, name length, and first-candidate selection are never allocation evidence. Unsupported families or ambiguous instances fail.

## Procedure

Run from the repository root:

```powershell
python .\scripts\rtl_ebb_mapping.py `
  -bitmap_path <bitmap folder> -kind <ccf|uncore|sram> [-ebb <EBB> ...]
```

Check the printed table. Every EBB must show 0 unresolved. For SRAM, exactly duplicated FC rows are removed: RTL paths must equal unique FC paths, not raw FC rows. Conflicting placements fail. PMUCS DRAM up/down macros legitimately share BP/WBP/MEM; uniqueness is by physical path. Preserve L2R filename step separately from RAM CSV Step (the sources can disagree); do not use RAM Step to override physical L2R evidence. Other modes retain their existing row-count behavior. Fix any nonzero status before continuing.

Counts and DFT consistency alone do not prove physical-instance allocation. Check the FC hierarchy against the selected reference's block (for example, `par_mlc` must not resolve to IFU under `par_fe`). Duplicate FC rows are not additional physical instances. Preserve previous outputs during investigations and do not use UDL/L2P derived from an invalid mapping.

Then tell the user the next step: `fc_to_udl.py` for the same EBBs (the script prints the command).

## Outputs

- Every domain stores mapping output under `rtl_to_ebb_array_list/`. SRAM/Core keeps flat `<EBB>_sram_rtl_path.csv` files and status CSVs there. CCF/Uncore mapping CSVs and per-EBB status files are grouped beneath `rtl_to_ebb_array_list/<EBB>/`. Do not create legacy mirror folders or uncore aliases. UDL, L2P, and summary discovery support both inner layouts.
- SRAM includes the CCF evidence columns plus `l2r_file,l2r_step,reference_step,l2r_instance,l2r_rows`. `RTL` is the physical RTL macro hierarchy reconstructed from L2R and the FC slice/core prefix; `reference_icl_instance` is the separate DFT placeholder interface. These mappings do not validate L2P bit coordinates. Do not regenerate UDL/L2P automatically.
- `rtl_to_ebb_array_list/<EBB>/<EBB>_ccf_rtl_path.csv` or `<EBB>_uncore_rtl_path.csv`: CCF/Uncore array lists. SRAM/Core files remain flat under `rtl_to_ebb_array_list/`. Uncore columns `Array name, BP, WBP, MEM, RTL, EBB`; CCF adds `reference_ram_name, reference_icl_instance, fc_ebb_path`.
- `rtl_to_ebb_array_list/<EBB>/<EBB>_rtl_mapping_status.csv`: that EBB's row of the status report.
- `rtl_to_ebb_array_list/rtl_to_ebb_mapping_by_bitmap_status.csv`: status for the EBBs in this run (FC rows, RTL paths, unresolved, missing data).
