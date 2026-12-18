---
name: ebb-query-net
description: Run Avalon query net for MBIST EBB bitmaps through KTMask on the user's live MaskView, save per-EBB nets under query_net, and tell the user which keyword to use for the FC extract. Use when the user shares an EBB bitmap path, a layout datapath, and a MaskView PID. Step 1 of the EBB flow (query net, FC extract, RTL-to-EBB mapping, UDL, L2P).
---

# EBB Query Net (step 1)

Finds every instance of each EBB in the layout and lists the mapped nets inside each instance box. Drives `KTMask` on the user's own MaskView over SSH. Next skill: `ebb-fc-extract`.

Script: [ebb_query_net.py](../../../scripts/ebb_query_net.py) (engine: `ebb_avalon.py`). Python standard library only; run on Windows with OpenSSH from the project root.

## Folder layout

The shared bitmap path is the input. The flow root is its parent folder (override with `-root`), and the script creates these folders there:

```text
<root>/
  <bitmap path>/        input bitmaps and the <domain>_ebb.list written by this step (ebb.list without a domain)
  query_net/<EBB>/      this step
  fc_extract/<EBB>/     step 2
  rtl_to_ebb_array_list/<EBB>/   step 3
  udl/<EBB>/            step 4
  l2p/<EBB>/            step 5
  l2r/                  L2R CSVs, supplied by the user
```

## Inputs

- `-bitmap_path`: folder holding the EBB bitmaps. Without `-ebb` or `-list`, the EBBs are the bitmap file names with the suffix stripped (`X.bitmap` and `X_mbist.map` both give EBB `X`; ignore the rest of the map file name and contents); if the folder has none, a single `*.list` or `*bitmap_list.txt` there is used.
- `-domain core|uncore|ccf|sram` (optional): names the EBB list this step creates.
- `-dp`: layout datapath on the host, for example `/nfs/pdx/disks/mpe_fib_003/Avalon_DB/TSMC_2nm/novaLake_CPU_8P_16E_Ext_r0_v0`. It must be the one loaded in the MaskView.
- `-maskview_pid`: PID of the user's running MaskView on `-host` (default `plxc25107.pdx.intel.com`). The PID must belong to the current user.
- SSH key via `-key` (default `~/.ssh/id_plxcag2221_Avalon`). Never ask for a key or password.
- The flow root and datapath must be on an NFS share mapped on Windows (for example `S:`); the script converts them to `/nfs/...` paths.

## Procedure

Before starting a new session, explain that the tested default is the NVL S28C CPU 816 TSMC 2nm layout on Oregon/PDX, using NVL S28C MBIST/PBIST collateral. For a different flavor, ask for its MaskView layout path, ION site and optional compute host, and any different bitmap, L2R, DFT/RAM reference, or PBIST UDL collateral. Oregon/PDX is `pdx`; QRRA/Ronler Acres is `ra`; Penang/PG is `png`. Do not assume that another site's access, ION group, Avalon setup, or collateral is compatible: obtain those details and validate them before use.

After obtaining the layout path, ask first for the domain and then which arrays or bitmaps to run, or whether to run all. Confirm the domain is supported by the relevant flow before running it.

For an independently launched session, the experimental interactive `scripts/start_maskview.sh` collects these choices and submits `scripts/launch_maskview.sh`. It records the domain, arrays or bitmaps, and collateral choices but does not apply them to the flow. Starting the session is not yet integrated with query-net or FC extraction; verify the allocated host, MaskView PID, layout, private display authentication, and connectivity before running either step. Never request credentials.

1. Confirm the MaskView PID is alive and the datapath is loaded in it.
2. Run:

   ```powershell
  python .\scripts\ebb_query_net.py `
     -bitmap_path <bitmap folder> -dp <datapath> -maskview_pid <pid>
   ```

   Add `-domain sram` (or `core`, `uncore`, `ccf`) if the user names the domain, `-ebb <EBB> ...` or `-list <file>` to run a subset, and `-layer` (default `M3`) to change the layer queried.
3. The script first writes the EBB list of all bitmaps found to `<bitmap path>/<domain>_ebb.list` (for example `sram_ebb.list`), or `<bitmap path>/ebb.list` when no domain is given, and overwrites it on each run. Later steps use that list when `-ebb`/`-list` are not given, so ask for the domain if it is not clear.
4. It then finds each instance with `CellSearch`, queries the nets in the instance box, keeps the mapped nets, and counts keyword hits in the saved nets. Parent wrappers are skipped only when a nested cell has exactly the same centre, size, rotation, mirror, and origin. Unrelated cells and cells with different geometry remain separate. Original cell indices are preserved (so indices may have gaps), including when resuming with `-reuse_work`.
5. Tell the user the next step: the keyword the FC extract regex should use for each EBB. The script prints a table with a suggested keyword, the hit counts, and a sample FC EBB path per keyword, plus the exact `ebb_fc_extract.py` command. The suggestion is the keyword that hits every net and gives the shortest path; the user confirms it. Keywords seen so far: `imemcore` (Uncore PRF, CCF PRF), `mem_dut` (Uncore PSR), `ibank` (CCF PSR). If no preset keyword covers every net, the script lists the most common path elements for the user to choose from.

## Outputs

- `query_net/<EBB>/raw_<EBB>_cell<N>.csv`: mapped nets per instance (`raw_net` header, same as the tool).
- `query_net/<EBB>/<EBB>_cells.csv`: instance geometry used by the FC extract.
- `query_net/<EBB>/<EBB>_query_net_summary.csv`: the tool's summary columns (cell path, centre, rotation, mirror, size, origin, orientation, corners). `Total bit count` is the mapped net count.
- `query_net/avalon_FC_Extraction_wrapper_<timestamp>.log`: tool-style log; the keyword suggestion has its own log in the same folder.
- `query_net/_work` holds generated csh scripts and raw KTMask output while running and is removed on success (`-keep_temp` keeps it).

## Speed and resuming

The share is slow from the PC (about 5-10 MB/s) and can fail transiently, so conversion of the raw KTMask output runs on the Avalon host with awk (`-local_convert` converts on the PC, `-workers` threads). A large EBB takes long: CCF PSR (960 instances) took about 86 min of KTMask plus 17 min of host conversion. If post-processing fails, rerun with `-reuse_work` to resume from `query_net/_work` without repeating the KTMask step.

## How it talks to Avalon

Each stage writes a csh script and runs it with `wash -n <groups> -X csh -f <script>` (default groups `fibgroup mfa hswfafi intelall`). The `-X` form is required: `wash -c "cmd args"` drops the arguments under csh. The script sources `Avalon.cshrc`, sets `CAM_CCM_ID` and `DISPLAY` from the MaskView process, then runs `KTMask SetOption -showInstArray Yes`, `CellSearch`, and `QueryNet`. Do not use other `KTMask` or `KTNet` commands without checking them first.

Side effects: `-showInstArray Yes` is set in the user's MaskView session, and sourcing `Avalon.cshrc` makes Avalon back up `~/Avalon/Favourites/cglobaloptions.tbl`, as the tool does.

## Checks and limits

- Verified against the tool on Uncore and CCF: raw net files are byte-identical for all instances (1,824 on CCF), and the summary matches except `Total bit count` and file paths.
- Orientation is mapped only for rotation/mirror combinations seen in the tool's summaries (0 or 180, with `MNONE` or `MX`); other values stop the run. Rotation 90 or 270 is unverified.
- `layout:NotMapped` nets are dropped. If every net is unmapped, check the layer and that the netlist is mapped in the session.
- A timeout (`-limit`, default 14400 s per remote script) or a hung KTMask leaves no output for that step; the log reports it.
