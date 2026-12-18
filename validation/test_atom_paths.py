import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import atom_pbist_l2p
import atom_data
import atom_rf_udl_derive
import cma_l2p
import cma_udl_derive


SCRIPTS = Path(__file__).absolute().parent.parent / "scripts"


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)


def run_script(name, *arguments):
    return subprocess.run([sys.executable, str(SCRIPTS / name), *map(str, arguments)],
                          check=True, capture_output=True, text=True)


class AtomPathTests(unittest.TestCase):
    def test_atom_rf_derives_udl_from_fc_extract(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            prefix = "/chip/sfc_atomslice0/par_asl/atoml_wrap/atoml/c0/arrp/arr/"
            write_csv(root / "fc" / "exprfmem0" / "exprfmem0_fc_extract.csv",
                      [["FC EBB Path", "EBB", "ORIGIN_FC-X", "ORIGIN_FC-Y", "ORIENTATION"],
                       [prefix + "exprfexmem0", "exprfmem0", 10, 20, "ROT_0_REF_0"],
                       [prefix + "exprfagmem0", "exprfmem0", 30, 40, "ROT_180_REF_X"]])
            run_script("atom_rf_udl_derive.py", "--fc-dir", root / "fc", "--output-dir", root / "udl",
                       "--ebb", "exprfmem0")
            with (root / "udl" / "exprfmem0" / "exprfmem0_udl_AI.csv").open(newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual([row[0] for row in rows], ["m0c0_iec_prf0", "m0c0_iec_prf2"])
            self.assertEqual(rows[0][1:], [prefix + "exprfexmem0", "exprfmem0", "10", "20", "ROT_0_REF_0"])

    def test_atom_rf_rejects_unrecognized_paths(self):
        with self.assertRaises(ValueError):
            atom_rf_udl_derive.logical_id("dcdata", "/unknown/dcdata[0]")

    def test_atom_rf_logical_id_families(self):
        core = "/chip/sfc_atomslice1/par_asr/atomr_wrap/atomr/c1/"
        bus = "/chip/sfc_atomslice1/par_asr/atomr_wrap/atomr/bus/"
        cases = [
            ("arsplitiq", core + "arrp/arr/ariqminst[0]ariqma", "m3c1_arr_ariqm"),
            ("dcdata", core + "mectp/mect/dcdata[0]", "m3c1_mec_dcdata"),
            ("dcfill", core + "mectp/mect/dcfill[0]", "m3c1_mec_dcfill"),
            ("dcstd", core + "mectp/mect/dcstd[0]", "m3c1_mec_dcstd"),
            ("exprfmem1", core + "arrp/arr/exprfexmem1", "m3c1_iec_prf0"),
            ("exprfmem2", core + "arrp/arr/exprfagmem2", "m3c1_iec_prf2"),
            ("frfpmem128", core + "fpap/fpa/frfpmem0qw0", "m3c1_fpc_frfpd"),
            ("frfpmem96", core + "fpap/fpa/frfpmem1qw0", "m3c1_fpc_frfpd"),
            ("l2c6", bus + "infrp/infr/l2c6_top/l2c6submarray.l2c6mem.ebb.mem[0]", "m3_l2_c6"),
        ]
        for ebb, path, expected in cases:
            with self.subTest(ebb=ebb, path=path):
                self.assertEqual(atom_rf_udl_derive.logical_id(ebb, path), expected)

    def test_atom_rf_rejects_duplicate_fc_paths_before_writing(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            path = "/chip/sfc_atomslice0/par_asl/atoml_wrap/atoml/c0/mectp/mect/dcdata[0]"
            row = [path, "dcdata", 1, 2, "ROT_0_REF_0"]
            write_csv(root / "fc" / "dcdata" / "dcdata_fc_extract.csv",
                      [["FC EBB Path", "EBB", "ORIGIN_FC-X", "ORIGIN_FC-Y", "ORIENTATION"], row, row])
            with self.assertRaisesRegex(ValueError, "duplicate"):
                atom_rf_udl_derive.derive(str(root / "fc"), str(root / "udl"), ["dcdata"])
            self.assertFalse((root / "udl").exists())

    def test_default_roots_match_existing_project_layout(self):
        parent = SCRIPTS.parent.parent
        project = parent / "L2P_generation" / "L2P_generation_results"
        nested = parent / "NVLS28C_N2P_L2P_db" / "L2P_generation" / "L2P_generation_results"
        if not project.is_dir() and nested.is_dir():
            project = nested
        self.assertEqual(Path(atom_pbist_l2p.ROOT), project / "atom_rf")
        self.assertEqual(Path(cma_l2p.ROOT), project / "atom_cma")
        self.assertEqual(Path(cma_udl_derive.ROOT), project / "atom_cma")
        self.assertEqual(Path(atom_data.default_atom_collateral_root("atom_ebb")),
                 project.parent / "input_collaterals" / "atom_rf")
        self.assertEqual(Path(atom_data.default_atom_collateral_root("atom_cma")),
                 project.parent / "input_collaterals" / "atom_cma")

    def test_default_data_root_supports_both_repository_locations(self):
        with tempfile.TemporaryDirectory() as work:
            parent = Path(work)
            sibling = parent / "L2P_generation" / "L2P_generation_results"
            nested = parent / "NVLS28C_N2P_L2P_db" / "L2P_generation" / "L2P_generation_results"
            self.assertEqual(Path(atom_data.default_atom_root("atom_rf", str(parent))), sibling / "atom_rf")
            nested.mkdir(parents=True)
            self.assertEqual(Path(atom_data.default_atom_root("atom_rf", str(parent))), nested / "atom_rf")
            sibling.mkdir(parents=True)
            self.assertEqual(Path(atom_data.default_atom_root("atom_cma", str(parent))), sibling / "atom_cma")

    def test_atom_collateral_root_is_sibling_to_results_root(self):
        with tempfile.TemporaryDirectory() as work:
            parent = Path(work)
            results = parent / "NVLS28C_N2P_L2P_db" / "L2P_generation" / "L2P_generation_results"
            results.mkdir(parents=True)
            collateral = parent / "NVLS28C_N2P_L2P_db" / "L2P_generation" / "input_collaterals" / "atom_rf"
            collateral.mkdir(parents=True)
            self.assertEqual(Path(atom_data.default_atom_collateral_root("atom_ebb", str(parent))), collateral)

    def test_custom_cma_input_root_supports_current_and_legacy_names(self):
        with tempfile.TemporaryDirectory() as work:
            parent = Path(work)
            root = parent / "atom_cma"
            legacy = parent / "atom_ebb"
            current = parent / "atom_rf"
            (legacy / "l2r").mkdir(parents=True)
            self.assertEqual(Path(atom_data.custom_cma_input_root(str(root))).resolve(), legacy)
            (current / "l2r").mkdir(parents=True)
            self.assertEqual(Path(atom_data.custom_cma_input_root(str(root))).resolve(), current)

    def test_pbist_custom_root(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "atom"
            write_csv(root / "udl" / "exprfmem0" / "exprfmem0_udl_AI.csv",
                      [["m0c0_ex_prf0", "/physical/exprfexmem0", "exprfmem0", 10, 20, "ROT_0_REF_0"]])
            write_csv(root / "l2r" / "prf0.csv",
                      [["#BANK", "RTL SIGNAL"], [0, "system/exprfexmem0/array[0][0]"]])
            write_csv(root / "bitmap" / "exprfmem0_raster.csv",
                      [["name", "unused", "x", "y"], ["array[0][0]", "", 1, 2]])
            run_script("atom_pbist_l2p.py", "-root", root, "-family", "prf0")
            output = root / "l2p" / "prf0" / "m0c0_ex_prf0.txt"
            self.assertIn("0,11.0,22.0", output.read_text(encoding="utf-8"))

    def test_pbist_array_ip_limits_generation_to_matching_family(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "atom"
            write_csv(root / "udl" / "exprfmem0" / "exprfmem0_udl_AI.csv",
                      [["m0c0_ex_prf0", "/physical/exprfexmem0", "exprfmem0", 10, 20, "ROT_0_REF_0"]])
            write_csv(root / "udl" / "frfpmem128" / "frfpmem128_udl_AI.csv",
                      [["m0c0_fec_frfpd", "/physical/frfpmem128qw0", "frfpmem128", 30, 40, "ROT_0_REF_0"]])
            write_csv(root / "l2r" / "prf0.csv",
                      [["#BANK", "RTL SIGNAL"], [0, "system/exprfexmem0/array[0][0]"]])
            write_csv(root / "l2r" / "frf.csv",
                      [["#BANK", "RTL SIGNAL"], [0, "system/frfpmem128qw0/array[0][0]"]])
            write_csv(root / "bitmap" / "exprfmem0_raster.csv",
                      [["name", "unused", "x", "y"], ["array[0][0]", "", 1, 2]])
            write_csv(root / "bitmap" / "frfpmem128_raster.csv",
                      [["name", "unused", "x", "y"], ["array[0][0]", "", 1, 2]])

            run_script("atom_pbist_l2p.py", "-root", root, "-array_ip", "exprfexmem0")

            self.assertTrue((root / "l2p" / "prf0" / "m0c0_ex_prf0.txt").is_file())
            self.assertFalse((root / "l2p" / "frfpd").exists())

    def test_cma_custom_roots(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "cma"
            l2r = Path(work) / "separate_l2r"
            fc_path = "/sfc_atomslice0/par_asl/atoml_wrap/atoml/c0/fec/msu/mswaypatch/mswaypatchmem.cma.mem[0]"
            signal = "system/smca/cpu0/core[0]/fec/msu/mswaypatch/mswaypatchmem/cma/mem[0]/array[0][0]"
            write_csv(root / "fc_extract" / "example" / "example_fc_extract.csv",
                      [["FC EBB Path", "EBB", "ORIGIN_FC-X", "ORIGIN_FC-Y", "ORIENTATION"],
                       [fc_path, "example", 10, 20, "ROT_0_REF_0"],
                       [fc_path, "other", 100, 200, "ROT_0_REF_0"]])
            write_csv(l2r / "way_patch.csv", [["#BANK", "RTL SIGNAL"], [0, signal]])
            write_csv(root / "arw_cma_bitmap_all" / "example_bitmap.csv",
                      [["name", "unused", "x", "y"], ["array[0][0]", "", 1, 2]])
            run_script("cma_udl_derive.py", "-root", root, "-l2r_dir", l2r, "-ebb", "example")
            self.assertTrue((root / "udl" / "example" / "example_udl_AI.csv").is_file())
            self.assertFalse((root / "udl" / "other").exists())
            run_script("cma_l2p.py", "-root", root, "-l2r_dir", l2r, "-ebb", "example")
            output = root / "l2p" / "fec" / "m0c0_fec.txt"
            self.assertIn("0,11.0,22.0", output.read_text(encoding="utf-8"))
            self.assertNotIn("# EBB Name                    : other", output.read_text(encoding="utf-8"))
            isolated = Path(work) / "isolated"
            run_script("cma_l2p.py", "-root", isolated, "-udl_dir", root / "udl",
                       "-out", isolated / "new_l2p", "-l2r_dir", l2r,
                       "-bitmap_dir", root / "arw_cma_bitmap_all", "-ebb", "example")
            self.assertEqual((isolated / "new_l2p" / "fec" / "m0c0_fec.txt").read_text(encoding="utf-8"),
                             output.read_text(encoding="utf-8"))
            result = subprocess.run([sys.executable, str(SCRIPTS / "cma_l2p.py"), "-root", str(isolated),
                                     "-udl_dir", str(root / "udl"), "-out", str(isolated / "new_l2p"),
                                     "-l2r_dir", str(l2r), "-bitmap_dir", str(root / "arw_cma_bitmap_all")],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("must be new or empty", result.stderr)


if __name__ == "__main__":
    unittest.main()