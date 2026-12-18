# NVL S28C L2P Project Summary

**Coverage:** Chat history through December 15, 2026

This document records project history and a snapshot of the flow. See [README.md](README.md) for current usage and validation instructions.

## Project Goal

Build a reusable flow for generating logical-to-physical (L2P) maps across MBIST and PBIST domains, validate results against existing tool output where available, and keep project collateral/results separate from reusable scripts.

## Milestones

- **October 2026:** Tool-generated L2P was used as validation evidence wherever available across Atom, Uncore, Core, and selected CCF cases; it was not a prerequisite for generating L2P. Historical CCF/Uncore comparisons reported matching logical rows and coordinates, with some files differing only in row order. Tool comparison was kept opt-in. Results were consolidated under per-EBB L2P folders, and query-net/FC-extract outputs were organized by domain.
- **November 2026:** Documentation and scripts were broadened beyond CCF/Uncore to cover SRAM, Atom PBIST, and Atom CMA PBIST. SRAM uses the same per-memory L2P output organization as CCF/Uncore, but obtains local coordinates from the cell bounding-box center in its `.map` input before applying placement orientation and origin.
- **December 14, 2026:** The reusable flow was organized under `S:\NVL_MBIST_PBIST_L2P_generation_flow`, with project data/results under `S:\NVLS28C_N2P_L2P_db\L2P_generation\L2P_generation_results`. Atom scripts were collected in the flow's `scripts` directory; automated checks were placed in `validation`. The data folder formerly named `SRAM` was renamed `core`; the processing option remains `-kind sram`. An independent Avalon/MaskView launcher and interactive setup were added. A targeted Uncore test completed query-net and FC extraction for 18 instances; all FC rows were reported `OK` against the existing reference.
- **December 15, 2026:** A domain-scoped runner was added at `S:\NVL_MBIST_PBIST_L2P_generation_flow\scripts\run_l2p_flow.py`. It requires explicit bitmap names for CCF, Core, Uncore, and Atom CMA, and an array-IP selector for Atom RF; it stops at the first failed stage. Core uses the existing SRAM mapping rules. Atom CMA generation is filtered to selected EBBs, and Atom RF generation is filtered to matching logical IDs. Comparison folders and the empty `compare_l2p.py` placeholder were moved under `S:\GG_tool_comparison`. The separate `S:\Avalon` VNC helper folder was removed; it was not a dependency of the L2P flow.

## CCF RTL-to-EBB and Array-High Lessons

- **Generic INTP references:** CCF mapping could not rely on the FC physical leaf having the same name as the DFT/RAM reference. The reference data uses generic `INTP` placeholder names. The mapping rules reconstruct the logical RTL hierarchy from the FC path and its array/way/bank/part indices, then form a lookup key using the physical IP/controller context, test name, and expected placeholder. PRF rules cover LRU, STMAP, and CV memories; PSR data/tag rules handle their own bank, way, part, and controller naming. The selected DFT/RAM context must resolve uniquely; missing or ambiguous matches stop mapping rather than being guessed.
- **Array-high omission:** The CCF PSR 4096x136 EBB initially generated `array` but omitted matching `array_high` bitmap targets and L2R rows. Its per-instance output needed both arrays (header example: `array,array_high`). The corrected run produced 576 instances across 68 files, with 548,864 bits per instance for the combined arrays.
- **Comparison bug and result:** The first comparison marked 96 instances as different because the comparison script retained only the tool's last block (`array_high`) and compared it with the AI's array-only output. After including both arrays and fixing the comparison to merge the tool's two blocks by FC path, all 96 instances with available comparison output matched: zero key mismatches and zero coordinate differences across 52.3 million rows. For the full set, additional input and geometry checks were used alongside tool comparisons wherever available.
- **Additional consistency checks:** UDL origins/orientations were checked across all 576 instances, and coordinates normalized to each instance's origin/orientation were checked against validated slices. An exhaustive comparison covered every row for 384 instances (`c0`-`c3`); the four large `c4`/`c5` files were sampled at 5,468 keys per instance across `array` and `array_high`. The largest observed difference was 0.001, attributed to three-decimal output rounding. These checks supplemented tool-based comparisons wherever results were available.
- **Ordering:** Row order differed in some files and was not treated as a correctness signal; comparisons focused on logical keys and coordinates. A sorting option was added separately for consumers that need deterministic `Bank,Row,Col,Bit` order.

## Current Flow Layout

- Reusable scripts, launcher, tests, and main flow documentation: `S:\NVL_MBIST_PBIST_L2P_generation_flow`
- Project results and historical domain outputs: `S:\NVLS28C_N2P_L2P_db\L2P_generation\L2P_generation_results` (`ccf`, `core`, `uncore`, `atom_rf`, `atom_cma`)
- Flow timing and summary artifacts live under each domain/run's `runtime/` folder (`flow_timing.csv`, and for the shared MBIST flow, `flow_summary.md`).
- Canonical source inputs: `S:\NVLS28C_N2P_L2P_db\L2P_generation\input_collaterals` with `ccf`, `core`, `uncore`, `atom_cma`, `atom_rf`, and `rtl_mapping_references` subfolders
- New runner outputs: `S:\NVLS28C_N2P_L2P_db\L2P_generation\L2P_generation_results\runs\<domain>_<selection>_<timestamp>` by default; the runner prompts for an alternate path and refuses to reuse a non-empty directory.
- Tool-comparison artifacts: `S:\GG_tool_comparison`
- Historical `compare_l2p.py`: an empty placeholder, not an implemented comparison utility.

The shared CCF/Core/Uncore chain is query-net -> FC extract -> RTL mapping -> UDL -> L2P. These MBIST domains use `rtl_to_ebb_array_list` as the mapping parent. Core/SRAM retains flat mapping files; CCF/Uncore may group files by EBB beneath the common parent. Atom CMA uses query-net -> CMA FC extract -> CMA UDL derivation -> CMA L2P, with its mapping under `udl/`. Atom RF uses its existing PBIST L2P generator and selected array-IP path; it does not run MaskView query-net.

## Inputs and Scope

- CCF, Core, and Uncore require selected bitmap names, L2R collateral, a DFT summary, a RAM reference, and an active MaskView session (layout data path, host, and PID).
- Atom CMA requires selected CMA bitmap/EBB names, its L2R collateral, and an active MaskView session. It uses its own CMA UDL/L2P stages.
- The saved Atom CMA runtime log records query-net, FC-extract, and UDL attempts, but no local L2P-generation stage. The four CMA L2P files in the result tree were generated by the tool owner, not by this flow.
- Atom RF requires an array-IP selector and Atom UDL, bitmap, and L2R inputs. UDL/bitmap directories default beneath the Atom root and can be overridden.
- The current supplied collateral baseline is **NVL S28C C-die only**. Other designs/dies require their own explicitly supplied collateral; paths are not inferred or substituted.
- `S:\NVLS28C_N2P_L2P_db\L2P_generation\input_collaterals\rtl_mapping_references\nvl_816_n2p_r0_ram_list_expected.csv` is the expected Core array-mapping result, not a runtime RAM-reference input. The runner uses `nvl_816_n2p_r0_ram_list_reference.csv` for the mapping step.
- Input-collateral folder names use lowercase `snake_case`; historical generated-output directories retain their established casing to avoid breaking existing scripts and references.
- `S:\NVLS28C_N2P_L2P_db\L2P_generation\input_collaterals\manifest.csv` inventories collateral paths and byte sizes. SHA-256 values are recorded for the small mapping-reference files; hashes are deliberately not computed for the bulk 39.8 GB bitmap/L2R/UDL corpus.
- Bitmap selection is explicit. The runner does not treat an omitted selection or `all` as permission to process every bitmap.

## Verification and Open Work

On December 15, 2026, the Windows validation suite ran **54 tests**, with **7 skipped** because Bash/WSL was unavailable. The runner's domain plans and selectors, Atom RF selection, Atom CMA EBB filtering, and runtime run-summary generation have focused tests.

A live full-flow run through Avalon/MaskView and L2P generation has **not** been performed with the new dispatcher. Bitmap-domain runs still require a live MaskView session and valid site/design collateral. Support for other sites/designs remains unverified. Run the dispatcher with `--dry-run` first, then execute only after confirming the selected inputs and session details.
