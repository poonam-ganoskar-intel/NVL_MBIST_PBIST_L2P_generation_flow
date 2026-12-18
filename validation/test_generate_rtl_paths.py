import unittest
from unittest.mock import patch

import generate_rtl_paths as mapping


class UncoreReferenceTests(unittest.TestCase):
    def test_bllc_package_is_recognized_and_normalized(self):
        path = "/nvlcdie_816_n2p_bllcpkg/cdie/sfc_d2d/par_misc/memory"
        self.assertEqual(mapping.fc_parts(path)[2:], ["sfc_d2d", "par_misc", "memory"])
        self.assertEqual(mapping.normalize(path), mapping.normalize("tb_top.cdie.sfc_d2d.par_misc.memory"))

    def setUp(self):
        self.fc = {
            "FC EBB Path": "/nvlcdie_816_n2ppkg/cdie/sfc_bcslice1/par_bsl/"
            "corel_wrap/corel/par_mlc/mlc/mlcc/mlcdatad/mlc6sram20/mlsram",
        }
        self.reference = {
            "IP": "sfc_bcslice1_par_bsl",
            "RAM Name": "mlc6sram20.mlsram",
            "ModuleName": "mlc_sram_n2_ext_mbist",
            "ip_instance": "mlc",
            "full_controller_instance": "controller",
            "MemInstance": "MEM1",
        }
        self.context = mapping.DftContext("BP122", "WBP0", "MEM1")

    def build(self, references):
        return mapping.build_uncore_row(
            "test_ebb", self.fc, {"sfc_bcslice1_par_bsl": references}, {}
        )

    def test_exact_name_requires_dft_resolution(self):
        with patch.object(mapping, "resolve_reference", return_value=(
            "mlc_interface_inst", self.context, self.context
        )):
            row = self.build([self.reference])
        self.assertEqual(row["Array name"], "mlc_sram_n2_ext_mbist")
        self.assertEqual(row["BP"], "BP122")

    def test_duplicate_reference_rows_are_not_ambiguous(self):
        with patch.object(mapping, "resolve_reference", return_value=(
            "mlc_interface_inst", self.context, self.context
        )):
            self.build([self.reference, dict(self.reference)])

    def test_shared_family_and_ifu_fallback_are_rejected(self):
        references = [
            dict(self.reference, **{"RAM Name": "mlc_c6s_dfx_wrapper_placeholder_INTP_0"}),
            dict(self.reference, **{
                "RAM Name": "IfDataBank_Chunks_0__IfDataBank_Instances_0__icdataarray_dfx_wrapper",
                "ModuleName": "ifu_arrays",
            }),
        ]
        with self.assertRaisesRegex(mapping.MappingError, "explicit physical-instance allocation rule"):
            self.build(references)

    def test_tied_references_are_not_resolved_by_order(self):
        other = dict(self.reference, MemInstance="MEM2")
        with patch.object(mapping, "resolve_reference", return_value=(
            "mlc_interface_inst", self.context, self.context
        )):
            for references in ([self.reference, other], [other, self.reference]):
                with self.assertRaisesRegex(mapping.MappingError, "found 2"):
                    self.build(references)

    def test_invalid_dft_reference_is_rejected(self):
        with patch.object(mapping, "resolve_reference", side_effect=mapping.MappingError("mismatch")):
            with self.assertRaisesRegex(mapping.MappingError, "found 0"):
                self.build([self.reference])


if __name__ == "__main__":
    unittest.main()
