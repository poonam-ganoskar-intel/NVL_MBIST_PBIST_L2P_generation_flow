---
name: fc-to-udl
description: Generate the user defined list (UDL) for each MBIST EBB by matching its RTL array list to its FC extract, saved per EBB under udl. Use after rtl-ebb-mapping. Step 4 of the EBB flow.
---

# FC to UDL (step 4)

Matches each array list row (RTL path) to the closest FC extract row of the same EBB and writes memory ID, FC path, EBB, origin, and orientation. Previous skill: `rtl-ebb-mapping`. Next skill: `udl-to-l2p`.

Script: [fc_to_udl.py](../../../scripts/fc_to_udl.py), which runs [generate_udl.py](../../../scripts/generate_udl.py). The folder layout is described in `ebb-query-net`.

## Inputs

- SRAM reads the flat `rtl_to_ebb_array_list/<EBB>_sram_rtl_path.csv`. L2R-backed mappings use the recorded `fc_ebb_path` to select an exact same-EBB FC row; no similarity scoring is used. Identical FC duplicates are collapsed, conflicting placements and duplicate mapping paths fail. Output is `<EBB>_udl_AI.csv`; shared BP/WBP/MEM IDs remain shared when a memory contains multiple physical macros.
- `rtl_to_ebb_array_list/<EBB>/*_rtl_path.csv` (exactly one per EBB) with `RTL`, `EBB`, `BP`, `WBP`, `MEM` columns.
- `fc_extract/<EBB>/<EBB>_fc_extract.csv`.
- Defaults `-L2PFF BP_WBP_MEM`, `-RTL_Header RTL`, `-EBB_Header EBB` form the memory ID and match the columns above.

## Procedure

Run from the repository root:

```powershell
python .\scripts\fc_to_udl.py -bitmap_path <bitmap folder> [-ebb <EBB> ...]
```

The script prints array list rows against UDL rows per EBB. They must be equal; a difference means array list rows found no FC row (see `No match found` in `udl/<EBB>/UDL_Generation.log`). Fix that before generating L2P.

Then tell the user the next step: the L2R CSVs (`Bank,Row,Col,Bit,SchematicPath`) must be in `<root>/l2r`, and the script prints the `udl_to_l2p.py` command. Say whether the `l2r` folder already has files.

## Outputs

- `udl/<EBB>/UDL_AI.csv`: memory ID, FC EBB path, EBB, origin X, origin Y, orientation (no header).
- `udl/<EBB>/AL_to_AE_ebb_mapping_table.csv` and `udl/<EBB>/UDL_Generation.log`.
