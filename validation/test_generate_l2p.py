import csv
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import generate_l2p


class CcfL2pTests(unittest.TestCase):
    def test_aggregate_header_counts_all_instances(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            rtl_map = root / "rtl.csv"
            rtl_map.write_text(
                "fc_ebb_path,EBB,RTL\n/fc1,ebb,macro.lru_array[0]\n/fc2,ebb,macro.lru_array[0]\n",
                encoding="utf-8",
            )
            (root / "llc_test.csv").write_text(
                "Bank,Row,Col,Bit,SchematicPath\n0,0,0,0,macro.lru_array[0].array[0][0][0]\n",
                encoding="utf-8",
            )
            args = SimpleNamespace(
                rtl_map=str(rtl_map), bitmap_dir=work, bitmapextension="bitmap",
                l2r_dir=work, output_dir=work, suffix="",
            )
            entries = [
                {"id": "BP1_WBP0_MEM1", "ebb": "ebb", "fc_path": path,
                 "orientation": "ROT_0_REF_0", "x0": 0, "y0": 0}
                for path in ("/fc1", "/fc2")
            ]
            with patch.object(generate_l2p, "canonical_ccf_path", return_value="macro"), \
                 patch.object(generate_l2p, "load_bitmap", return_value=({"array[0][0][0]": (1, 2)}, "array", 1)):
                generate_l2p.generate_from_rtl_map(args, entries, logging.getLogger("test"))
            output = (root / "BP1_WBP0_MEM1.txt").read_text(encoding="utf-8")
            self.assertIn("# Total bits                  : 2\n", output)
            self.assertIn("# Bitmap file(s)              : ebb.bitmap\n", output)
            with (root / "l2p_generation_check_status.csv").open(newline="", encoding="utf-8") as source:
                self.assertEqual(len(list(csv.DictReader(source))), 2)


if __name__ == "__main__":
    unittest.main()