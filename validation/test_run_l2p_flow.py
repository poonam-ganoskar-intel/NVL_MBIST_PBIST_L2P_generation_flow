import csv
import os
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import run_l2p_flow


def args_for(domain):
    return SimpleNamespace(
        domain=domain,
        root="flow-root",
        results_dir="run-root",
        bitmap_dir="bitmap-dir",
        bitmaps=["selected_ebb"],
        array_ip=["array/path"],
        l2r_dir="l2r-dir",
        udl_dir="udl-dir",
        dft_summary="dft.dftSummary",
        ram_reference="ram_list.csv",
        dp="/nfs/layout",
        maskview_pid=123,
        maskview_host="compute-host",
        ssh_key="key-file",
        user="user",
        groups="group1 group2",
        avalon_source_file="/nfs/Avalon.cshrc",
        keyword=None,
    )


def write_empty_file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)


class DomainFlowPlanTests(unittest.TestCase):
    def test_bitmap_selection_is_exact_and_never_expands_all(self):
        with tempfile.TemporaryDirectory() as work:
            bitmap_dir = Path(work)
            (bitmap_dir / "selected.bitmap").write_text("", encoding="utf-8")
            (bitmap_dir / "other_mbist.map").write_text("", encoding="utf-8")
            self.assertEqual(run_l2p_flow.resolve_bitmaps(str(bitmap_dir), "ccf", ["selected.bitmap"]),
                             ["selected"])
            with self.assertRaisesRegex(ValueError, "'all' is not accepted"):
                run_l2p_flow.resolve_bitmaps(str(bitmap_dir), "ccf", ["all"])
            with self.assertRaisesRegex(ValueError, "not found"):
                run_l2p_flow.resolve_bitmaps(str(bitmap_dir), "ccf", ["missing"])

    def test_atom_cma_bitmap_filename_resolves_to_ebb(self):
        with tempfile.TemporaryDirectory() as work:
            bitmap_dir = Path(work)
            (bitmap_dir / "selected_bitmap.csv").write_text("", encoding="utf-8")
            (bitmap_dir / "other_bitmap.csv").write_text("", encoding="utf-8")
            self.assertEqual(run_l2p_flow.resolve_bitmaps(str(bitmap_dir), "atom-cma", ["selected_bitmap.csv"]),
                             ["selected"])

    def test_ccf_runs_only_selected_bitmap_through_shared_chain(self):
        plan = run_l2p_flow.build_plan(args_for("ccf"), ["selected_ebb"])
        scripts = [Path(argv[1]).name for argv in plan]
        self.assertEqual(scripts, ["ebb_query_net.py", "ebb_fc_extract.py", "rtl_ebb_mapping.py",
                                   "fc_to_udl.py", "udl_to_l2p.py"])
        self.assertIn("selected_ebb", plan[0])
        self.assertIn("run-root", plan[0])
        self.assertIn("-kind", plan[2])
        self.assertEqual(plan[2][plan[2].index("-kind") + 1], "ccf")

    def test_core_uses_sram_mapping_rules(self):
        plan = run_l2p_flow.build_plan(args_for("core"), ["selected_ebb"])
        mapping = next(argv for argv in plan if argv[1].endswith("rtl_ebb_mapping.py"))
        l2p = next(argv for argv in plan if argv[1].endswith("udl_to_l2p.py"))
        self.assertEqual(mapping[mapping.index("-kind") + 1], "sram")
        self.assertEqual(l2p[l2p.index("-kind") + 1], "sram")

    def test_atom_cma_uses_cma_keyword_and_selected_bitmap(self):
        plan = run_l2p_flow.build_plan(args_for("atom-cma"), ["selected_ebb"])
        scripts = [Path(argv[1]).name for argv in plan]
        self.assertEqual(scripts, ["ebb_query_net.py", "ebb_fc_extract.py", "cma_udl_derive.py", "cma_l2p.py"])
        self.assertEqual(plan[0][plan[0].index("-domain") + 1], "cma")
        self.assertEqual(plan[1][plan[1].index("-keyword_set") + 1], "CMA")
        self.assertIn("selected_ebb", plan[2])
        self.assertIn("selected_ebb", plan[3])

    def test_atom_rf_runs_only_selected_array_ip_generator(self):
        plan = run_l2p_flow.build_plan(args_for("atom-rf"))
        self.assertEqual(len(plan), 1)
        self.assertTrue(plan[0][1].endswith("atom_pbist_l2p.py"))
        self.assertEqual(plan[0][plan[0].index("-array_ip") + 1], "array/path")
        self.assertIn("run-root", plan[0])

    def test_default_results_path_is_unique_and_domain_scoped(self):
        path = run_l2p_flow.default_results_directory("project-root", "ccf", ["EBB 1"], "20261215_123456")
        self.assertEqual(path, os.path.join("project-root", "runs", "ccf_EBB_1_20261215_123456"))

    def test_results_path_prompt_accepts_custom_directory(self):
        args = args_for("ccf")
        args.results_dir = None
        args.dry_run = True
        chosen = run_l2p_flow.choose_results_directory(args, ["selected_ebb"], lambda _: "custom-output")
        self.assertEqual(chosen, os.path.abspath("custom-output"))

    def test_ccf_defaults_resolve_domain_inputs_and_shared_references(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "results"
            inputs = root.parent / "L2P_generation" / "input_collaterals"
            write_empty_file(inputs / "ccf" / "bitmaps" / "selected.bitmap")
            write_empty_file(inputs / "ccf" / "l2r" / "reference.csv")
            write_empty_file(inputs / "rtl_mapping_references" / run_l2p_flow.DFT_SUMMARY_NAME)
            write_empty_file(inputs / "rtl_mapping_references" / run_l2p_flow.RAM_REFERENCE_NAME)
            args = run_l2p_flow.parse_args([
                "--domain", "ccf", "--root", str(root), "--bitmap", "selected",
                "--dp", "/nfs/layout", "--maskview-host", "host", "--maskview-pid", "123",
            ])

            self.assertEqual(run_l2p_flow.validate_args(args), ["selected"])
            self.assertEqual(args.bitmap_dir, str(inputs / "ccf" / "bitmaps"))
            self.assertEqual(args.l2r_dir, str(inputs / "ccf" / "l2r"))
            self.assertEqual(args.dft_summary, str(inputs / "rtl_mapping_references" / run_l2p_flow.DFT_SUMMARY_NAME))
            self.assertEqual(args.ram_reference, str(inputs / "rtl_mapping_references" / run_l2p_flow.RAM_REFERENCE_NAME))

    def test_core_uses_shared_ram_reference_and_keeps_expected_list_separate(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "results"
            inputs = root.parent / "L2P_generation" / "input_collaterals"
            write_empty_file(inputs / "core" / "bitmaps" / "selected_mbist.map")
            write_empty_file(inputs / "core" / "l2r" / "reference.csv")
            write_empty_file(inputs / "rtl_mapping_references" / run_l2p_flow.DFT_SUMMARY_NAME)
            write_empty_file(inputs / "rtl_mapping_references" / run_l2p_flow.RAM_REFERENCE_NAME)
            expected_array_list = inputs / "rtl_mapping_references" / "nvl_816_n2p_r0_ram_list_expected.csv"
            write_empty_file(expected_array_list)
            args = run_l2p_flow.parse_args([
                "--domain", "core", "--root", str(root), "--bitmap", "selected",
                "--dp", "/nfs/layout", "--maskview-host", "host", "--maskview-pid", "123",
            ])

            self.assertEqual(run_l2p_flow.validate_args(args), ["selected"])
            self.assertEqual(args.ram_reference,
                             str(inputs / "rtl_mapping_references" / run_l2p_flow.RAM_REFERENCE_NAME))
            self.assertNotEqual(args.ram_reference, str(expected_array_list))

    def test_atom_rf_defaults_resolve_separate_input_tree(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "results"
            inputs = root.parent / "L2P_generation" / "input_collaterals" / "atom_rf"
            write_empty_file(inputs / "bitmaps" / "prf.csv")
            write_empty_file(inputs / "l2r" / "prf0.csv")
            write_csv(inputs / "udl" / "exprfmem0" / "exprfmem0_udl_AI.csv",
                      [["m0c0_ex_prf0", "/physical/exprfexmem0", "exprfmem0", 10, 20, "ROT_0_REF_0"]])
            args = run_l2p_flow.parse_args([
                "--domain", "atom-rf", "--root", str(root), "--array-ip", "exprfexmem0",
            ])

            run_l2p_flow.validate_args(args)
            self.assertEqual(args.bitmap_dir, str(inputs / "bitmaps"))
            self.assertEqual(args.l2r_dir, str(inputs / "l2r"))
            self.assertEqual(args.udl_dir, str(inputs / "udl"))

    def test_run_summary_reports_per_ebb_counts_and_timings(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "run"
            ebb = "itn2prfsupnl1rh1wh512x64bha04"
            output = root / "l2p" / ebb / "memory.txt"
            write_empty_file(output)
            write_csv(root / "runtime" / "flow_timing.csv", [
                ["step", "started", "minutes", "ebbs", "status"],
                ["query_net", "2026-12-15 10:00:00", "1.25", "1", "ok"],
            ])
            write_csv(root / "runtime" / "l2p_by_ebb.csv", [
                ["EBB", "started", "minutes", "status", "memories_expected", "memories_generated", "l2p_files", "mapped_bits"],
                [ebb, "2026-12-15 10:02:00", "2.500", "ok", 1, 1, 1, 32],
            ])
            write_csv(root / "query_net" / ebb / f"{ebb}_cells.csv", [["cell"], ["inst0"]])
            write_csv(root / "fc_extract" / ebb / f"{ebb}_fc_extract.csv", [["FC EBB Path"], ["path0"]])
            write_csv(root / "rtl_to_ebb_array_list" / ebb / f"{ebb}_ccf_rtl_path.csv",
                      [["RTL", "EBB"], ["rtl0", ebb]])
            write_csv(root / "udl" / ebb / f"{ebb}_udl_AI.csv", [["id0", "path0", ebb, 1, 2, "ROT_0_REF_0"]])
            write_csv(root / "l2p" / ebb / "l2p_generation_check_status.csv",
                      [["MemoryID", "EBB", "FCPath", "MappedBits", "OutputFile"],
                       ["memory0", ebb, "path0", 32, str(output)]])
            args = args_for("ccf")
            args.results_dir = str(root)

            report_path = run_l2p_flow.write_run_summary(args, [ebb], "completed")
            report = Path(report_path).read_text(encoding="utf-8")

            self.assertIn("| query_net | 2026-12-15 10:00:00 | 1.250 | 1 | ok |", report)
            self.assertIn("| PRF | " + ebb, report)
            self.assertIn("1/1", report)
            self.assertIn("32", report)
            self.assertIn("2.500", report)
            self.assertIn("### L2P Time by EBB Type", report)
            self.assertIn("|  | **Total** |", report)

    def test_atom_rf_run_summary_is_arraywise(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "run"
            output = root / "l2p" / "prf0" / "m0c0_ex_prf0.txt"
            write_empty_file(output)
            write_csv(root / "l2p" / "summary_and_log" / "l2p_generation_summary_test.csv", [
                ["L2P_name", "L2P_Generation_Status", "L2P_Path", "total_bits", "FC_Path"],
                ["m0c0_ex_prf0", "Generated", str(output), 30, "/physical/exprfexmem0"],
                ["m0c0_ex_prf0", "Generated", str(output), 30, "/physical/exprfexmem1"],
            ])
            args = args_for("atom-rf")
            args.results_dir = str(root)

            report_path = run_l2p_flow.write_run_summary(args, ["exprfexmem"], "completed")
            report = Path(report_path).read_text(encoding="utf-8")

            self.assertIn("## L2P by Array", report)
            self.assertIn("m0c0_ex_prf0", report)
            self.assertIn("2/2", report)
            self.assertIn("60", report)
            self.assertIn("**Total**", report)

    def test_runner_writes_summary_on_success_and_failure(self):
        for return_code, expected_status in ((0, "completed"), (7, "failed")):
            with self.subTest(return_code=return_code), tempfile.TemporaryDirectory() as work:
                root = Path(work) / "results"
                inputs = root.parent / "L2P_generation" / "input_collaterals" / "atom_rf"
                write_empty_file(inputs / "bitmaps" / "prf.csv")
                write_empty_file(inputs / "l2r" / "prf0.csv")
                write_csv(inputs / "udl" / "exprfmem0" / "exprfmem0_udl_AI.csv",
                          [["m0c0_ex_prf0", "/physical/exprfexmem0", "exprfmem0", 10, 20, "ROT_0_REF_0"]])
                args = run_l2p_flow.parse_args([
                    "--domain", "atom-rf", "--root", str(root), "--array-ip", "exprfexmem0",
                    "--results-dir", str(root / "run"),
                ])
                with patch("run_l2p_flow.subprocess.run", return_value=SimpleNamespace(returncode=return_code)):
                    result = run_l2p_flow.run(args)
                report = (root / "run" / "runtime" / "run_summary.md").read_text(encoding="utf-8")
                self.assertEqual(result, return_code)
                self.assertIn(f"Status: **{expected_status}**", report)
                if return_code:
                    self.assertIn("Stopped at: `atom_pbist_l2p.py (exit 7)`", report)


if __name__ == "__main__":
    unittest.main()