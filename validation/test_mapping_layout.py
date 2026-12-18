import csv
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ebb_flow as flow


class MappingLayoutTests(unittest.TestCase):
    def test_atom_cma_does_not_create_mapping_directory(self):
        for signal in ({"domain": "cma"}, {"keyword_set": "CMA"}):
            with self.subTest(signal=signal), tempfile.TemporaryDirectory() as work:
                bitmap = Path(work) / "bitmaps"
                bitmap.mkdir()
                root = Path(work) / "results"
                args = SimpleNamespace(bitmap_path=str(bitmap), root=str(root), ebb=["example"],
                                       list=None, **signal)
                flow.resolve_flow(args)
                self.assertFalse((root / "rtl_to_ebb_array_list").exists())
                self.assertTrue((root / "query_net").is_dir())
                self.assertTrue((root / "fc_extract").is_dir())

    def test_mbist_still_creates_mapping_directory(self):
        for signal in ({"domain": "ccf"}, {"domain": "core"}, {"domain": "uncore"},
                       {"keyword_set": "EBB"}, {}):
            with self.subTest(signal=signal), tempfile.TemporaryDirectory() as work:
                bitmap = Path(work) / "bitmaps"
                bitmap.mkdir()
                root = Path(work) / "results"
                args = SimpleNamespace(bitmap_path=str(bitmap), root=str(root), ebb=["example"],
                                       list=None, **signal)
                flow.resolve_flow(args)
                self.assertTrue((root / "rtl_to_ebb_array_list").is_dir())

    def test_suggested_command_uses_actual_script_directory(self):
        with patch.object(flow, "SCRIPT_DIR", os.path.join("some folder", "scripts")):
            self.assertEqual(flow.script_command("fc_to_udl.py"),
                             f'python "{os.path.join("some folder", "scripts", "fc_to_udl.py")}"')

    def test_sram_is_flat_and_discoverable_without_kind(self):
        with tempfile.TemporaryDirectory() as work:
            args = SimpleNamespace(root=os.path.join(work, "SRAM"))
            root = Path(flow.mapping_root(args))
            root.mkdir(parents=True)
            mapping = root / "example_sram_rtl_path.csv"
            mapping.touch()
            self.assertEqual(root.name, "rtl_to_ebb_array_list")
            self.assertEqual(flow.mapping_files(args, "example"), [str(mapping)])

    def test_explicit_sram_kind_uses_flat_layout(self):
        args = SimpleNamespace(root="custom_root", kind="sram")
        self.assertEqual(flow.mapping_root(args), os.path.join("custom_root", "rtl_to_ebb_array_list"))

    def test_core_root_uses_flat_layout_before_mapping_exists(self):
        args = SimpleNamespace(root=os.path.join("project", "core"))
        self.assertEqual(flow.mapping_root(args), os.path.join("project", "core", "rtl_to_ebb_array_list"))

    def test_legacy_ccf_layout_is_preserved(self):
        with tempfile.TemporaryDirectory() as work:
            args = SimpleNamespace(root=work, kind="ccf")
            root = Path(flow.mapping_root(args))
            target = root / "example"
            target.mkdir(parents=True)
            mapping = target / "example_ccf_rtl_path.csv"
            mapping.touch()
            self.assertEqual(root.name, "rtl_to_ebb_array_list")
            self.assertEqual(flow.mapping_files(args, "example"), [str(mapping)])

    def test_timing_and_summary_files_use_runtime_folder(self):
        root = "project_root"
        self.assertEqual(flow.runtime_file(root, flow.TIMING_FILE),
                         os.path.join(root, "runtime", "flow_timing.csv"))
        self.assertEqual(flow.runtime_file(root, flow.SUMMARY_FILE),
                         os.path.join(root, "runtime", "flow_summary.md"))

    def test_record_step_creates_and_resets_runtime_timing_file(self):
        with tempfile.TemporaryDirectory() as work:
            flow.record_step(work, "query_net", 0, 1, "ok")
            timing = Path(work) / "runtime" / "flow_timing.csv"
            self.assertTrue(timing.is_file())
            self.assertIn("query_net", timing.read_text(encoding="utf-8"))
            flow.reset_timing(work)
            self.assertFalse(timing.exists())

    def test_record_ebb_l2p_timing_appends_per_ebb_runtime_data(self):
        with tempfile.TemporaryDirectory() as work:
            flow.record_ebb_l2p_timing(work, "ebb0", "2026-12-15 12:00:00", 1.25,
                                       "ok", 8, 8, 4, 1024)
            path = Path(work) / "runtime" / "l2p_by_ebb.csv"
            with path.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["EBB"], "ebb0")
            self.assertEqual(rows[0]["minutes"], "1.250")
            self.assertEqual(rows[0]["memories_generated"], "8")


if __name__ == "__main__":
    unittest.main()
