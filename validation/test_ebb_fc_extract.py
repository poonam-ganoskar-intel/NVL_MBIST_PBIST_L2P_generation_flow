import csv
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ebb_avalon as engine


class FCExtractTests(unittest.TestCase):
    def setUp(self):
        self.logger = logging.getLogger("fc_extract_tests")

    def cell(self, path, **changes):
        return dict(path=path, cx=1, cy=2, rotation="0", mirror="MNONE",
                    height=4, width=6, ox=0, oy=0, **changes)

    def test_nested_identical_geometry_keeps_deepest_cell(self):
        cells = [self.cell("/wrapper"), self.cell("/wrapper/macro"), self.cell("/wrapper/macro/leaf")]
        self.assertEqual(engine.unique_query_cells(cells, self.logger), [cells[2]])

    def test_other_geometry_and_unrelated_paths_are_not_merged(self):
        cells = [self.cell("/wrapper"), self.cell("/wrapper/macro"),
                 self.cell("/other"), self.cell("/wrapper2")]
        cells[1]["width"] = 7
        self.assertEqual(engine.unique_query_cells(cells, self.logger), cells)

    def test_fc_duplicate_origins_allow_equivalent_number_formatting(self):
        rows = [("/macro", "ebb", "1", "2.000", "ROT_0_REF_0"),
                ("/macro", "ebb", "1.000", "2", "ROT_0_REF_0"),
                ("/other", "ebb", "1", "2", "ROT_0_REF_0")]
        self.assertEqual(engine.unique_fc_rows(rows, self.logger), [rows[0], rows[2]])

    def test_fc_conflicts_and_invalid_origins_fail(self):
        row = ("/macro", "ebb", "1", "2", "ROT_0_REF_0")
        for other in [("/macro", "ebb", "3", "2", "ROT_0_REF_0"),
                      ("/macro", "ebb", "1", "2", "ROT_180_REF_0"),
                      ("/macro", "ebb", "NaN", "2", "ROT_0_REF_0"),
                      ("/macro", "ebb", "invalid", "2", "ROT_0_REF_0")]:
            with self.subTest(other=other), self.assertLogs(self.logger, level="ERROR"):
                with self.assertRaises(ValueError):
                    engine.unique_fc_rows([row, other], self.logger)

    def test_extract_deduplicates_and_preserves_existing_file_on_conflict(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "fc_extract" / "ebb"
            folder.mkdir(parents=True)
            output = folder / "ebb_fc_extract.csv"
            args = SimpleNamespace(root=work, user="test", no_post_files=True,
                                   keyword="sramsubbnk", keyword_set="EBB", local_fc=True)
            cell = {"cell": "0", "path": "/wrapper", "ox": "1", "oy": "2",
                    "orientation": "ROT_0_REF_0"}
            observations = [(cell, 1, 1, ["/macro"]), (dict(cell, cell="1"), 1, 1, ["/macro"])]
            with patch.object(engine, "require_query_net"), \
                    patch.object(engine, "setup_logger", return_value=(self.logger, "")), \
                    patch.object(engine, "local_results", return_value=observations):
                self.assertEqual(engine.run_fc_extract(args, ["ebb"]), 0)
                with output.open(newline="") as handle:
                    self.assertEqual(len(list(csv.DictReader(handle))), 1)
                before = output.read_bytes()
                observations[1] = (dict(cell, cell="1", ox="3"), 1, 1, ["/macro"])
                with self.assertLogs(self.logger, level="ERROR"), self.assertRaises(ValueError):
                    engine.run_fc_extract(args, ["ebb"])
                self.assertEqual(output.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
