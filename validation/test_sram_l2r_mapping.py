import csv
import tempfile
import unittest
from pathlib import Path

import generate_rtl_paths as mapping


class SramL2rMappingTests(unittest.TestCase):
    def setUp(self):
        self.relative = "par_mlc.mlc.mlcc.mlcdatad.mlc6sram20.mlsram"
        self.fc = {
            "FC EBB Path": "/nvlcdie_816_n2ppkg/cdie/sfc_bcslice1/par_bsl/"
            "corel_wrap/corel/" + self.relative.replace(".", "/")
        }
        self.reference = {
            "IP": "sfc_bcslice1_par_bsl", "ModuleName": "mlc_sram_n2_ext_mbist",
            "RAM Name": "mlc_c6s_dfx_wrapper_placeholder_INTP_4",
            "MemInstance": "MEM5", "IP BistPort": "WBP0", "Step": "1",
            "ip_instance": "sfc_bcslice1_par_bsl.corel_wrap_corel.par_mlc."
            "mlc_mbist_wrap__sram_controller_0__mlc_sram_ext_mbist",
        }
        self.reference["full_controller_instance"] = self.reference["ip_instance"] + ".controller"
        self.icl = self.reference["ip_instance"] + "." + self.reference["RAM Name"] + "_interface_inst"
        self.context = mapping.DftContext("BP122", "WBP0", "MEM5")
        self.contexts = {
            self.icl: self.context,
            self.reference["full_controller_instance"]: mapping.DftContext("BP122", "WBP0", ""),
        }

    def write_l2r(self, root, filename, prefixes):
        with (root / filename).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Bank", "Row", "Col", "Bit", "SchematicPath"])
            for prefix in prefixes:
                writer.writerow([0, 0, 0, 0, "nhmpkg.core_top.core." + prefix
                                 + ".super_bank_gen[0].super_bank.bank_gen[0].bank.array.array[0][0][1]"])

    def build(self, index, references=None):
        return mapping.build_sram_row(
            "example", self.fc,
            {"sfc_bcslice1_par_bsl": references or [self.reference]},
            self.contexts, index,
        )

    def test_physical_path_selects_controller_and_mem_despite_reference_step(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.write_l2r(root, "MLC_SRAM_N2_EXT_MBIST__CONTROLLER0_step0_MEM5.csv",
                           [self.relative, self.relative])
            row = self.build(mapping.load_sram_l2r(root))
        self.assertEqual(row["BP"], "BP122")
        self.assertEqual(row["MEM"], "MEM5")
        self.assertEqual(row["reference_icl_instance"], self.icl)
        self.assertEqual(row["l2r_step"], "0")
        self.assertEqual(row["reference_step"], "1")
        self.assertEqual(row["l2r_rows"], "2")
        self.assertIn(".par_mlc.mlc.", row["RTL"])
        self.assertNotEqual(row["RTL"], self.icl)

    def test_ambiguous_l2r_allocation_fails(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for mem in (5, 6):
                self.write_l2r(root, f"MLC_SRAM_N2_EXT_MBIST__CONTROLLER0_step0_MEM{mem}.csv",
                               [self.relative])
            with self.assertRaisesRegex(mapping.MappingError, "found 2"):
                self.build(mapping.load_sram_l2r(root))

    def test_wrong_controller_and_missing_physical_instance_fail(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.write_l2r(root, "MLC_SRAM_N2_EXT_MBIST__CONTROLLER1_step0_MEM5.csv",
                           [self.relative])
            with self.assertRaisesRegex(mapping.MappingError, "found 0"):
                self.build(mapping.load_sram_l2r(root))
        with self.assertRaisesRegex(mapping.MappingError, "found 0"):
            self.build({})

    def test_pmucs_up_down_are_distinct_physical_instances_in_same_mem(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            prefix = "par_pm.pm.mlbtrs.pmucmem_wrap.pmdram_n2[0].dram_n2_inst."
            self.write_l2r(root, "PMUCS_MBIST__WBP0_step0_MEM1.csv",
                           [prefix + "dram_n2_dn", prefix + "dram_n2_up"])
            index = mapping.load_sram_l2r(root)
        self.assertEqual(len(index), 2)
        self.assertEqual({rows[0]["mem"] for rows in index.values()}, {"MEM1"})


if __name__ == "__main__":
    unittest.main()
