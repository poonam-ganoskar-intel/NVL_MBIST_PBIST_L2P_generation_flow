import csv
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import sram_l2p


class SramL2pTests(unittest.TestCase):
    def test_center_coordinates_and_missing_bit_fail_closed(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "summary_and_log").mkdir()
            bitmap = root / "example_mbist.map"
            target = "super_bank_gen[0].super_bank/bank_gen[0].bank/array/array[0][0][1]"
            bitmap.write_text(f"*,0,0,0,1,cell,{target},2:4:6:8\n")
            self.assertEqual(list(sram_l2p.load_cell_centers(bitmap).values()), [(4, 6)])
            prefix = "par_pm.pm.iram"
            filename = "PMUCS_MBIST__WBP0_step0_MEM5.csv"
            with (root / filename).open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["Bank", "Row", "Col", "Bit", "SchematicPath"])
                writer.writerow([0, 0, 0, 0, "nhmpkg.core_top.core." + prefix + "." + target.replace("/", ".")])
            fields = ["fc_ebb_path", "EBB", "BP", "WBP", "MEM", "l2r_file", "l2r_instance", "l2r_rows"]
            with (root / "mapping.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerow(dict(zip(fields, ["physical", "example", "BP1", "WBP0", "MEM5",
                                                    filename, prefix, "1"])))
            args = SimpleNamespace(rtl_map=str(root / "mapping.csv"), bitmap_dir=str(root),
                                   bitmapextension="map", l2r_dir=str(root), output_dir=str(root), suffix="_AI")
            entries = [dict(fc_path="physical", ebb="example", id="BP1_WBP0_MEM5",
                            x0=10, y0=20, orientation="ROT_180_REF_X")]
            sram_l2p.generate(args, entries, logging.getLogger("test"))
            output = root / "BP1_WBP0_MEM5_AI.txt"
            self.assertIn("0,0,0,0,6.0,26.0", output.read_text())
            output.unlink()
            bitmap.write_text(f"*,0,0,0,1,cell,{target.replace('[1]', '[2]')},2:4:6:8\n")
            with self.assertRaisesRegex(ValueError, "Unmapped bitmap target"):
                sram_l2p.generate(args, entries, logging.getLogger("test"))
            self.assertFalse(output.exists())

    def test_duplicate_bitmap_targets_fail(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "example.map"
            line = "*,0,0,0,0,cell,array[0][0][0],0:0:1:1\n"
            path.write_text(line * 2)
            with self.assertRaisesRegex(ValueError, "Duplicate bitmap target"):
                sram_l2p.load_cell_centers(path)

    def test_way_address_bitmap_has_same_cell_center_semantics(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "example.map"
            path.write_text("*,0,0,0,104,0,0,cell,array[104][0][0],2:4:6:8\n")
            self.assertEqual(sram_l2p.load_cell_centers(path), {"array[104][0][0]": (4, 6)})


if __name__ == "__main__":
    unittest.main()
