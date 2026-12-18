# L2P Generation Flow

This repository contains scripts for Logical-to-Physical (L2P) maps used by both MBIST and Atom PBIST. Project inputs and generated results are stored separately. An L2P file associates each logical memory bit address with its full-chip physical coordinates. The flow joins three kinds of evidence: a logical-to-net mapping (L2R), a bitmap that gives cell coordinates inside an EBB, and the placed instance origin and orientation from the full-chip layout.

`scripts/` contains the reusable generation scripts. `NVLS28C_N2P_L2P_db/L2P_generation/L2P_generation_results/` contains historical outputs and per-run results; canonical source inputs are kept beside it in `NVLS28C_N2P_L2P_db/L2P_generation/input_collaterals/`. Project data is not included in this repository. The flow families share the same purpose and output concept, but their inputs and scripts are not interchangeable.

## Start Here

1. Select the domain: CCF, Core, Uncore, Atom CMA, or Atom RF.
2. Check that the selected domain's collateral exists and belongs to the design and die being processed. The supplied baseline is **NVL S28C C-die only**.
3. For CCF, Core, Uncore, and Atom CMA, prepare a live MaskView session and select explicit bitmap/EBB names. Atom RF instead uses existing UDLs and an array-IP selector; it does not require MaskView.
4. Run `scripts/run_l2p_flow.py` with `--dry-run`, check the printed inputs and stages, then remove `--dry-run` to execute.
5. Review the run report and generation summaries before using the L2P files. A completed command alone does not establish complete mapping coverage.

Run the examples from the flow repository root. Values in angle brackets are placeholders to replace, not literal PowerShell arguments.

## Collateral Terms

| Input | Purpose |
| --- | --- |
| Bitmap or `.map` | Identifies the selected EBB's cells and their local geometry. |
| L2R | Relates logical memory addresses to physical nets or instances. |
| DFT summary and RAM reference | Provide logical and test context for CCF/Core/Uncore RTL-to-EBB mapping. The shared `nvl_816_n2p_r0_ram_list_reference.csv` is the input; `nvl_816_n2p_r0_ram_list_expected.csv` is a comparison result, not a runtime input. |
| UDL | Associates logical memory IDs with placed physical instances, origins, and orientations. The runner generates it for bitmap domains; Atom RF consumes existing UDLs. |
| MaskView layout session | Provides full-chip net and placement information for query-net and FC extraction. It is not required for Atom RF. |

## Inputs Required by Domain

Supply the matching collateral for the design and die you process. A custom set can replace the default sibling `input_collaterals/` tree by using `--collateral-root` and, when needed, `--bitmap-dir`, `--l2r-dir`, `--udl-dir`, `--dft-summary`, or `--ram-reference`.

| Domain | Required inputs | Selection/runtime inputs | Optional overrides |
| --- | --- | --- | --- |
| CCF | CCF `.bitmap` files; CCF L2R files; DFT summary; RAM reference CSV | One or more `--bitmap` EBB names; live MaskView layout; `--dp`, `--maskview-host`, and `--maskview-pid` | `--collateral-root`, `--bitmap-dir`, `--l2r-dir`, `--dft-summary`, `--ram-reference`, `--keyword` |
| Core/SRAM | Core `.map`/bitmap files; Core L2R files; DFT summary; RAM reference CSV | One or more `--bitmap` EBB names; live MaskView layout; `--dp`, `--maskview-host`, and `--maskview-pid` | `--collateral-root`, `--bitmap-dir`, `--l2r-dir`, `--dft-summary`, `--ram-reference`, `--keyword` |
| Uncore | Uncore `.bitmap` files; Uncore L2R files; DFT summary; RAM reference CSV | One or more `--bitmap` EBB names; live MaskView layout; `--dp`, `--maskview-host`, and `--maskview-pid` | `--collateral-root`, `--bitmap-dir`, `--l2r-dir`, `--dft-summary`, `--ram-reference`, `--keyword` |
| Atom CMA | CMA bitmap/EBB files; Atom CMA L2R templates | One or more `--bitmap` CMA EBB names; live MaskView layout; `--dp`, `--maskview-host`, and `--maskview-pid` | `--collateral-root`, `--bitmap-dir`, `--l2r-dir`, `--keyword`, `-l2r_file` and `-id` in the standalone script |
| Atom RF | Atom RF UDL files or extractable FC data; Atom RF L2R templates; Atom RF bitmap CSVs | One or more `--array-ip` logical IDs, family names, array-IP selectors, FC-path components, or exact FC paths | `--collateral-root`, `--udl-dir`, `--l2r-dir`, `--bitmap-dir`; MaskView is not required |

For shared CCF/Core/Uncore runs, the DFT summary and RAM reference must describe the same die/design as the bitmaps and L2R collateral. For Atom RF derivation, instead of existing UDL files, provide existing per-EBB FC extracts with `--fc-dir`; the derivation output and L2P input directory must be new or empty where specified by the script. For custom collateral, output filenames and hierarchy conventions must match the supported domain format; supplying arbitrary similarly named files does not validate or infer a design.

## Input Collaterals

The NVL S28C C-die source inputs are organized separately from generated results:

```text
L2P_generation/input_collaterals/
	ccf/{bitmaps,l2r}/
	core/{bitmaps,l2r}/
	uncore/{bitmaps,l2r}/
	atom_cma/{bitmaps,l2r}/
	atom_rf/{bitmaps,l2r,udl}/
	rtl_mapping_references/
		core/
	manifest.csv
```

## Flow Overview

| Domain | Selection | Main path to L2P | MaskView |
| --- | --- | --- | --- |
| [`ccf`](#ccf) | Bitmap/EBB names | Query net -> FC extract -> CCF mapping -> UDL -> L2P | Required |
| [`core`](#core-sram) | Bitmap/EBB names | Query net -> FC extract -> SRAM mapping -> UDL -> L2P | Required |
| [`uncore`](#uncore) | Bitmap/EBB names | Query net -> FC extract -> Uncore mapping -> UDL -> L2P | Required |
| [`atom-cma`](#atom-cma) | CMA bitmap/EBB names | Query net -> CMA FC extract -> CMA UDL derivation -> CMA L2P | Required |
| [`atom-rf`](#atom-rf) | Array IP, FC path component, or logical ID | Existing UDL + bitmap + L2R -> Atom PBIST L2P | Not required |

The runner processes one domain per invocation and stops at the first failed stage. For bitmap domains, supply one or more explicit EBB names; an omitted selection or `all` never means every bitmap. For Atom RF, `--array-ip` accepts one or more selectors.

### Shared MBIST Stages

CCF, Core, and Uncore use the following stages. Paths in this table are relative to the chosen run directory.

| Step | Script | What it does | Main output |
| --- | --- | --- | --- |
| 1. Query net | `ebb_query_net.py` | Queries nets and instance geometry from the live MaskView session through KTMask/Avalon; suggests a path keyword | `query_net/<EBB>/` |
| 2. FC extract | `ebb_fc_extract.py` | Cuts each queried net at the selected keyword to identify the placed EBB instance, origin, and orientation | `fc_extract/<EBB>/<EBB>_fc_extract.csv` |
| 3. RTL-to-EBB mapping | `rtl_ebb_mapping.py` | Matches FC paths against the DFT summary and RAM reference; Core also uses L2R instance evidence | `rtl_to_ebb_array_list/` |
| 4. FC to UDL | `fc_to_udl.py` | Joins the array list and FC extract to create UDL rows containing the logical memory ID, physical path, origin, orientation, and EBB | `udl/<EBB>/` |
| 5. UDL to L2P | `udl_to_l2p.py` | Matches UDL instances to L2R logical addresses and bitmap cells, applies instance orientation/origin, and writes coordinates | `l2p/<EBB>/` |

Query-net and FC extract require a loaded MaskView layout; later stages run locally. Investigate unresolved, ambiguous, or missing matches before using the results.

## Running a Domain

The examples below start in `S:\NVL_MBIST_PBIST_L2P_generation_flow`. They use the default sibling collateral tree shown above. Replace the placeholders, inspect the `--dry-run` output, then remove `--dry-run` to execute. A dry run validates inputs and prints commands; it does not generate outputs or run reports.

The runner prompts for a results directory and suggests a timestamped folder under `L2P_generation_results/runs/`. Press Enter to accept it, or use `--results-dir <new-directory>` to avoid the prompt. Actual runs reject existing non-empty directories. For query-based domains, it also prompts for an FC keyword after query-net; Enter uses the domain preset (`EBB` or `CMA`), or supply `--keyword` in advance.

Override inputs when needed with `--collateral-root`, `--bitmap-dir`, `--l2r-dir`, `--udl-dir` (Atom RF), `--dft-summary`, and `--ram-reference`; use `--help` for all options. For other designs or sites, supply and verify the matching collateral, layout, host, and access settings; those configurations are not yet verified.

### CCF

**Inputs:** `input_collaterals/ccf/bitmaps/`, `input_collaterals/ccf/l2r/`, and the shared DFT summary and RAM reference in `input_collaterals/rtl_mapping_references/`. Select CCF EBB names and provide the active MaskView layout path, host, and PID.

**Steps:** Query net -> FC extract -> CCF RTL-to-EBB mapping -> UDL -> L2P. The bitmap supplies relative X/Y coordinates that are transformed using the instance origin and orientation.

**Outputs:** `query_net/<EBB>/`, `fc_extract/<EBB>/`, `rtl_to_ebb_array_list/<EBB>/`, `udl/<EBB>/`, and per-memory L2P files under `l2p/<EBB>/`. See `runtime/` and each EBB's `summary_and_log/` for reports.

```powershell
python .\scripts\run_l2p_flow.py --domain ccf --bitmap <EBB-name> --dp <layout-datapath> --maskview-host <host> --maskview-pid <pid> --dry-run
```

### Core (SRAM)

**Inputs:** `input_collaterals/core/bitmaps/`, `input_collaterals/core/l2r/`, and the shared DFT summary and RAM reference. Select Core EBB names and provide the MaskView layout path, host, and PID.

**Steps:** Query net -> FC extract -> SRAM RTL-to-EBB mapping -> UDL -> L2P. Mapping validates physical instances using L2R and reference data. The runner's domain is `core`; the underlying processing kind is `sram`.

**Outputs:** The query, FC, UDL, and L2P paths follow the shared MBIST layout. Core mapping files are flat `rtl_to_ebb_array_list/<EBB>_sram_rtl_path.csv` files; L2P files are under `l2p/<EBB>/`.

```powershell
python .\scripts\run_l2p_flow.py --domain core --bitmap <EBB-name> --dp <layout-datapath> --maskview-host <host> --maskview-pid <pid> --dry-run
```

### Uncore

**Inputs:** `input_collaterals/uncore/bitmaps/`, `input_collaterals/uncore/l2r/`, and the shared DFT summary and RAM reference. Select Uncore EBB names and provide the MaskView layout path, host, and PID.

**Steps:** Query net -> FC extract -> Uncore RTL-to-EBB mapping -> UDL -> L2P. Like CCF, Uncore uses bitmap-relative coordinates and the placed instance transform.

**Outputs:** `query_net/<EBB>/`, `fc_extract/<EBB>/`, `rtl_to_ebb_array_list/<EBB>/`, `udl/<EBB>/`, and per-memory L2P files under `l2p/<EBB>/`.

```powershell
python .\scripts\run_l2p_flow.py --domain uncore --bitmap <EBB-name> --dp <layout-datapath> --maskview-host <host> --maskview-pid <pid> --dry-run
```

### Atom CMA

**Inputs:** `input_collaterals/atom_cma/bitmaps/` and `input_collaterals/atom_cma/l2r/`. Select CMA bitmap/EBB names and provide the MaskView layout path, host, and PID. CMA derives its own UDL mapping; it does not use the shared CCF/Core/Uncore DFT/RAM mapping stage.

**Steps:** Query net -> CMA FC extract -> derive UDLs and L2R mapping -> generate CMA L2P for the selected EBBs. If a selected bitmap contains both `array` and `array_high`, CMA L2P automatically processes each L2R-template/logical-ID pair in a separate bounded chunk.

**Outputs:** `query_net/<EBB>/`, `fc_extract/<EBB>/`, `udl/<EBB>/`, `udl/cma_udl_mapping.csv`, `udl/cma_udl_unmatched.csv`, and canonical `l2p/<array>/<logical-memory-ID>.txt` files. Array names use hardware-oriented labels such as `l2data`, `l2data_ecc`, `l2tag_lru`, `l2tag_tsp`, `artblwlkrm`, and `fec`. Each array keeps its own `summary_and_log/l2p_generation_summary_combined.csv` when available. Review unmatched instances and per-array summaries.

```powershell
python .\scripts\run_l2p_flow.py --domain atom-cma --bitmap <EBB-name> --dp <layout-datapath> --maskview-host <host> --maskview-pid <pid> --dry-run
```

The four CMA L2P files in the historical result tree were supplied by the tool owner; they are not evidence of a local CMA L2P generation run.

### Atom RF

**Inputs:** Existing UDLs under `input_collaterals/atom_rf/udl/`, L2R templates under `input_collaterals/atom_rf/l2r/`, and bitmap CSVs under `input_collaterals/atom_rf/bitmaps/`. Select an array IP, exact FC path component, full FC path, or logical memory ID that matches the UDL. MaskView is not required.

**Steps:** Match the selected UDL instances to L2R templates and bitmap cells, then apply their placement origins and orientations to generate L2P.

**Outputs:** `l2p/<family>/<logical-memory-ID>.txt` and `l2p/summary_and_log/`. One logical-ID file can contain multiple physical instances. The run report is organized by logical array ID.

```powershell
python .\scripts\run_l2p_flow.py --domain atom-rf --array-ip <array-ip-or-logical-id> --dry-run
```

To derive RF UDLs from existing FC extracts instead of using the supplied UDL collateral, run the following from the repository root. The FC directory must contain per-EBB `<EBB>/<EBB>_fc_extract.csv` files. The output UDL directory must be new or empty; unrecognized RF hierarchy, duplicate paths, and invalid placements are errors. These hierarchy rules are validated against the supplied NVL S28C C-die references, not other designs.

```powershell
python .\scripts\atom_rf_udl_derive.py --fc-dir <fc-extract-directory> --output-dir <new-results-directory>\udl
python .\scripts\atom_pbist_l2p.py -root <new-results-directory> -udl_dir <new-results-directory>\udl -l2r_dir <atom-rf-l2r-directory> -bitmap_dir <atom-rf-bitmap-directory>
```

The derivation reads all ten configured EBBs by default; use `--ebb` to select a subset. The standalone L2P command above runs all configured families, so a subset of UDLs requires a compatible `-family` or `-array_ip` selection. Alternatively, pass the generated directory to the domain runner with `--udl-dir` and use a separate empty `--results-dir`. Derivation from existing extracts does not rerun query-net or FC extraction.

## MaskView Setup

`start_maskview.sh` only starts the independent MaskView session and records the selected bitmap/domain inputs. Its collateral-root default is `NVLS28C_N2P_L2P_db/L2P_generation/input_collaterals`. For bitmap domains, read `host.txt` and `maskview.pid` from the session directory and pass them to the runner. Atom RF does not require that launcher.

To submit an experimental independent session interactively from a Linux ION entry host:

```bash
bash /path/to/scripts/start_maskview.sh
```

After the layout path, the setup asks for the bitmap domain and explicit bitmap/EBB names. It supports CCF, Core, Uncore, and Atom CMA; Atom RF uses the array-IP runner instead. It also offers Oregon/PDX (`pdx`), QRRA/Ronler Acres (`ra`), and Penang/PG (`png`). Supply the site's ION group, Avalon setup, and `wash` groups when requested. A blank compute host lets ION select one. The script confirms the choices before submitting a time-limited job and records the domain, selected bitmaps, collateral root, and current C-die-only collateral scope in `<session-directory>.inputs`. The launcher and session directory must be accessible on the selected host.

`scripts/launch_maskview.sh` is an experimental Linux launcher for an independent MaskView with a private X display. Run it on an Avalon host in an appropriately managed `ion`/`wash` session with a timeout:

```bash
bash /path/to/scripts/launch_maskview.sh /path/to/layout /path/to/new-session-directory
```

The session directory must not already exist. The launcher writes `host.txt`, `maskview.pid`, `maskview.log`, and display authentication there, and runs until MaskView exits or the launcher is stopped. It requires Xvfb, xauth, mcookie, Avalon access, and a license. The query/extract scripts do not yet start this launcher automatically; their connection to its private display requires separate setup.

## Advanced: Individual Scripts

The domain runner is the recommended entry point. The commands below are for users who need to run or investigate individual stages and must supply consistent input and output roots themselves.

### CCF and Uncore Stages

From the repository root, the command pattern is:

```powershell
python .\scripts\ebb_query_net.py -bitmap_path <bitmaps> -dp <datapath> -maskview_pid <pid> -domain <ccf|uncore>
python .\scripts\ebb_fc_extract.py -bitmap_path <bitmaps> -dp <datapath> -maskview_pid <pid> -keyword <keyword>
python .\scripts\rtl_ebb_mapping.py -bitmap_path <bitmaps> -kind <ccf|uncore>
python .\scripts\fc_to_udl.py -bitmap_path <bitmaps>
python .\scripts\udl_to_l2p.py -bitmap_path <bitmaps> -kind <ccf|uncore>
```

Replace placeholders with the actual paths, MaskView PID, FC-extract keyword, and domain. The first step prints suggested keywords and the next command. Use `-ebb` or `-list` to restrict the run to selected EBBs. By default, the parent directory of `-bitmap_path` is the flow root; `-root` overrides it. Put the DFT summary, RAM reference CSV, and L2R CSVs in that root, or pass supported path options to the relevant scripts. EBB-specific L2R files can be placed in `l2r/<EBB>/`.

### Core/SRAM Stages

In the NVL S28C project data, outputs are under `L2P_generation_results/core/` (formerly `SRAM/`); source bitmaps and L2R files are under `input_collaterals/core/`. The processing kind remains `sram`; existing historical logs and summaries may still show the old folder path.

SRAM uses the same query/FC/UDL concepts but requires physical-instance allocation to be verified against both L2R and the DFT/RAM references. Run RTL mapping and L2P with `-kind sram`:

```powershell
python .\scripts\rtl_ebb_mapping.py -bitmap_path <bitmaps> -kind sram
python .\scripts\fc_to_udl.py -bitmap_path <bitmaps>
python .\scripts\udl_to_l2p.py -bitmap_path <bitmaps> -kind sram
```

CCF, Core, and Uncore array-list outputs use the `rtl_to_ebb_array_list/` parent folder. Core/SRAM writes flat `<EBB>_sram_rtl_path.csv` files there; CCF and Uncore may group their files under per-EBB subfolders. Generation uses cell-center coordinates from SRAM `.map` bitmap rows and validates that the UDL and RTL map cover the same unique physical instances. Missing or duplicate mappings are errors, not guessed assignments.

The SRAM output organization and data rows are already similar to CCF/Uncore: `udl_to_l2p.py -kind sram` places each EBB's per-memory text files in `l2p/<EBB>/`, with logical `Bank,Row,Col,Bit` fields and `FC_X,FC_Y` coordinates. SRAM keeps a separate generation path because its instance allocation must be validated against L2R evidence and its `.map` provides bounding boxes rather than the relative point coordinates used by CCF/Uncore.

The coordinate conventions differ because the bitmap formats provide different geometry. The CCF/Uncore `.bitmap` already supplies relative X/Y coordinates for each logical array target; L2P applies the placement orientation to those coordinates and adds the instance origin. SRAM `.map` rows instead provide cell bounds, so L2P calculates `(xmin + xmax) / 2` and `(ymin + ymax) / 2` for each mapped cell before applying the same orientation-and-origin transform. Thus, “cell center” describes how SRAM derives its local coordinate from its input; it is not an extra adjustment applied to CCF/Uncore coordinates.

### Atom RF Standalone

Atom PBIST does not use the shared Avalon query/FC/mapping/L2P command chain. The `scripts/atom_pbist_l2p.py` script consumes UDL files under `input_collaterals/atom_rf/udl/<EBB>/`, templates in `input_collaterals/atom_rf/l2r/`, and bitmap CSVs in `input_collaterals/atom_rf/bitmaps/`. It matches each L2R template's hierarchy tokens to the UDL physical instances and bitmap cell indices, then applies the placement origin and orientation. Generated files go under `L2P_generation/L2P_generation_results/atom_rf/l2p/` by default.

Run all configured families, or select families with `-family`:

```powershell
python .\scripts\atom_pbist_l2p.py
python .\scripts\atom_pbist_l2p.py -family prf0 prf2
```

The default output root is `NVLS28C_N2P_L2P_db/L2P_generation/L2P_generation_results/atom_rf/`; input folders default to `input_collaterals/atom_rf/`. Use `-root <atom_rf output path>` when outputs belong elsewhere, and pass `-udl_dir`, `-l2r_dir`, and `-bitmap_dir` to override inputs. The script writes `l2p/<family>/<logical-memory-ID>.txt` and a generation summary under `l2p/summary_and_log/`. A logical ID may combine multiple physical EBB instances in one output file. The supported families and their L2R templates/instance patterns are defined in `FAMILIES` in `atom_pbist_l2p.py`; their bitmap filenames are defined in `BITMAPS` in the same script.

### Atom CMA Standalone

Atom CMA has a separate path because its UDL mapping is derived from full-chip FC extracts and Atom PBIST L2R templates. `scripts/cma_udl_derive.py` creates per-EBB UDLs and the mapping consumed by `scripts/cma_l2p.py`. Bitmap and L2R inputs default to `input_collaterals/atom_cma/bitmaps/` and `input_collaterals/atom_cma/l2r/`; derived UDLs, mapping, L2P outputs, and summaries are written under `L2P_generation_results/atom_cma/`.

From the repository root, run the UDL derivation before L2P generation:

```powershell
python .\scripts\cma_udl_derive.py
python .\scripts\cma_l2p.py
```

The default output root is `NVLS28C_N2P_L2P_db/L2P_generation/L2P_generation_results/atom_cma/`. Both scripts accept `-root <atom_cma output path>` and `-l2r_dir <L2R path>`; `cma_l2p.py` also accepts `-bitmap_dir`, `-l2r_file`, and `-id` for explicit filtering. For paired `array`/`array_high` bitmaps, it uses temporary `<l2r-stem>__<logical-ID>` chunk folders to bound memory and large-L2R work. After each child chunk succeeds, its TXT and summary files are moved into the canonical `l2p/<array-name>/` and `l2p/<array-name>/summary_and_log/` folders, and the temporary wrapper is removed. It exits with a failure if any child chunk fails. Large L2R templates report row-scan progress at 500,000-row intervals so long paired-array runs remain observable. Review `udl/cma_udl_unmatched.csv` after derivation and the per-chunk summaries after generation. Resolve any missing instance or bitmap-cell matches before using the output.

## Outputs and Validation

Each actual runner attempt writes `runtime/run_summary.md` when the report can be created, including after a failed stage. It records stage status and timing, plus available coverage and output counts for the selected EBBs or Atom RF array IDs. Other artifacts depend on the stages and domain that ran:

| Run-relative path | Contents |
| --- | --- |
| `query_net/<EBB>/` | Queried nets and instance information for bitmap domains. |
| `fc_extract/<EBB>/` | Extracted full-chip instance paths, origins, and orientations. |
| `rtl_to_ebb_array_list/` | CCF/Core/Uncore RTL-to-EBB mapping; Core files are flat, while CCF/Uncore can use per-EBB folders. |
| `udl/` | Generated placement mapping for bitmap domains, including CMA mapping and unmatched reports. Atom RF reads its UDL from the input tree instead. |
| `l2p/` | Generated per-memory coordinate files; layout depends on the domain as described above. |
| `l2p/<array>/summary_and_log/` | Per-array L2P generation summaries; this is the canonical layout for Atom CMA array folders. Shared MBIST CCF/Core/Uncore runs use `l2p/<EBB>/summary_and_log/` when applicable. |
| `runtime/flow_timing.csv` | Available stage durations and status. |
| `runtime/l2p_by_ebb.csv` | Per-EBB L2P timing and coverage for the shared MBIST flow. |
| `runtime/flow_summary.md` | Shared MBIST per-EBB row and file counts after a successful L2P stage. |

Files for stages that did not run may be absent, especially after failures. Per-EBB L2P timing is separate from other run-level stage timing; PRF/PSR subtotals are grouped by EBB name.

For all L2P families, check the summary and log before handing off generated text files. Every expected memory/instance should have status `Generated`; investigate missing rows, duplicate matches, unmapped bitmap cells, or any other status. A generated file is only trustworthy when the report shows complete logical-to-physical coverage. Bitmap-only cells without corresponding L2R logical addresses do not receive invented logical addresses.

The result trees under `NVLS28C_N2P_L2P_db/L2P_generation/L2P_generation_results/` include prior outputs. Historical comparison folders are organized under `S:\GG_tool_comparison/`; they are evidence for those specific runs, not a guarantee that every current script configuration has been rerun against the tool. The moved `compare_l2p.py` there is an empty placeholder, not an implemented comparison utility.

Run the automated checks from the repository root:

```powershell
python -B -m unittest discover -s validation -t .
```

## Script Roles

`ebb_flow.py` centralizes shared MBIST folder layout, EBB discovery, timing, and run summaries. `ebb_avalon.py` handles the query-net and FC-extract interactions. `generate_rtl_paths.py`, `generate_udl.py`, and `generate_l2p.py` implement the underlying mapping and coordinate-generation logic. The Atom PBIST generators are intentionally separate because their L2R hierarchy parsing and memory grouping differ from the shared CCF/Uncore flow.

See [project_summary.md](project_summary.md) for historical milestones, comparisons, and technical lessons.
