import collections
import csv
import sys
import tempfile
import unittest
from pathlib import Path

import cma_l2p


class CmaL2pPairedArrayTests(unittest.TestCase):
    def test_detector_accepts_expected_ebb_filename_and_pair_prefixes(self):
        with tempfile.TemporaryDirectory() as work:
            bitmap_dir = Path(work)
            with (bitmap_dir / "paired_bitmap.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["header"])
                writer.writerow(["array[0][0][0][0]", "hierarchy", 1, 2])
                writer.writerow(["array_high[0][0][0][0]", "hierarchy", 3, 4])

            self.assertEqual(cma_l2p.detect_paired_arrays(str(bitmap_dir), ["paired"]), {"paired"})

    def test_normalizes_abinazmi_template_names_for_folders_and_ids(self):
        self.assertEqual(cma_l2p.normalize_l2r_stem("abinazmi_l2_cache_4M_lru"), "l2tag_lru")
        self.assertEqual(cma_l2p.normalize_l2r_stem("abinazmi_l2_cache_4M_tsp"), "l2tag_tsp")
        self.assertEqual(cma_l2p.normalize_l2r_stem("abinazmi_l2_cache_4M_data"), "l2data")
        self.assertEqual(cma_l2p.normalize_l2r_stem("abinazmi_l2_cache_4M_data_ecc"), "l2data_ecc")
        self.assertEqual(cma_l2p.normalize_gid("m0_l2tag_abinazmi_l2_cache_4M_lru", "abinazmi_l2_cache_4M_lru"), "m0_l2tag_lru")
        self.assertEqual(cma_l2p.normalize_gid("m0_l2_abinazmi_l2_cache_4M_data", "abinazmi_l2_cache_4M_data"), "m0_l2data")
        self.assertEqual(cma_l2p.normalize_gid("m0_l2_abinazmi_l2_cache_4M_data", "abinazmi_l2_cache_4M_data_ecc"), "m0_l2data_ecc")
        self.assertEqual(cma_l2p.normalize_l2r_stem("tablewalker"), "artblwlkrm")
        self.assertEqual(cma_l2p.normalize_l2r_stem("way_patch"), "fec")
        self.assertEqual(cma_l2p.normalize_gid("m0c0_arr_tablewalker", "tablewalker"), "m0c0_arr_artblwlkrm")
        self.assertEqual(cma_l2p.normalize_gid("m0c0_fec_way_patch", "way_patch"), "m0c0_fec")

    def test_consolidates_chunk_output_to_canonical_array_folder(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            chunk = root / "l2data__m0"
            nested = chunk / "l2data"
            nested.mkdir(parents=True)
            (nested / "m0_l2data.txt").write_text("# m0_l2data\n", encoding="utf-8")
            summary_dir = chunk / "summary_and_log"
            summary_dir.mkdir()
            with (summary_dir / "summary.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["L2P_name", "L2P_Path"])
                writer.writerow(["m0_l2data", str(nested / "m0_l2data.txt")])

            cma_l2p.consolidate_paired_chunk(str(chunk), str(root), "abinazmi_l2_cache_4M_data")

            target = root / "l2data" / "m0_l2data.txt"
            self.assertTrue(target.is_file())
            self.assertFalse(chunk.exists())
            combined = root / "l2data" / "summary_and_log" / "summary.csv"
            self.assertTrue(combined.is_file())
            self.assertIn(str(target), combined.read_text(encoding="utf-8"))

    def test_chunk_pairs_are_unique_by_template_and_logical_id(self):
        mapping = collections.defaultdict(list)
        mapping[("data", "cluster0")].append(("m0_data", "/fc0", "paired"))
        mapping[("data", "cluster1")].append(("m0_data", "/fc1", "paired"))
        mapping[("ecc", "cluster0")].append(("m0_data", "/fc2", "paired"))

        pairs = cma_l2p.paired_chunk_pairs(mapping, {"paired"})
        self.assertEqual(pairs, [("data", "m0_data", "paired"), ("ecc", "m0_data", "paired")])


if __name__ == "__main__":
    unittest.main()
