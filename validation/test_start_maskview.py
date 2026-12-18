import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "requires Bash on Linux")
class InteractiveLaunchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.session = self.root / "session"
        self.arguments = self.root / "ion_args"
        ion = self.root / "ion"
        ion.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$MOCK_ION_ARGS"\n', encoding="utf-8")
        ion.chmod(0o755)
        self.environment = os.environ.copy()
        self.environment["PATH"] = str(self.root) + os.pathsep + self.environment["PATH"]
        self.environment["MOCK_ION_ARGS"] = str(self.arguments)
        self.script = Path(__file__).absolute().parent.parent / "scripts" / "start_maskview.sh"

    def run_setup(self, answers):
        return subprocess.run(["bash", str(self.script)], input="\n".join(answers) + "\n",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, env=self.environment)

    def test_default_pdx_submission(self):
        result = self.run_setup(["", "", "CCF", "itn2prfsupnl1rh1wh512x64bha04", "", "", "", "", "", "", str(self.session), "", "y"])
        self.assertEqual(result.returncode, 0, result.stderr)
        args = self.arguments.read_text(encoding="utf-8").splitlines()
        self.assertEqual(args[args.index("--site") + 1], "pdx")
        self.assertNotIn("--host", args)
        self.assertIn("/nfs/pdx/disks/mpe_fib_003/Avalon_DB/TSMC_2nm/novaLake_CPU_8P_16E_Ext_r0_v0", args)
        metadata = Path(str(self.session) + ".inputs").read_text()
        self.assertIn("flavor=NVL S28C CPU 816", metadata)
        self.assertIn("domain=ccf", metadata)
        self.assertIn("bitmaps=itn2prfsupnl1rh1wh512x64bha04", metadata)
        self.assertIn("collateral_scope=NVL S28C C-die only", metadata)
        self.assertIn("Bitmaps/EBBs: itn2prfsupnl1rh1wh512x64bha04", result.stdout)

    def test_other_flavor_ronler_acres(self):
        result = self.run_setup(["n", "Other NVL", "/layout/other", "Uncore", "all", "QRRA", "compute42", "/data/other",
                                 "y", "/data/other/bitmap /data/other/l2r", "/ra/group", "/ra/Avalon.cshrc",
                                 "group1 group2", str(self.session), "600", "y"])
        self.assertEqual(result.returncode, 0, result.stderr)
        args = self.arguments.read_text(encoding="utf-8").splitlines()
        self.assertEqual(args[args.index("--site") + 1], "ra")
        self.assertEqual(args[args.index("--host") + 1], "compute42")
        self.assertIn("AVALON_SOURCE=/ra/Avalon.cshrc", args)
        self.assertIn("QRRA/Ronler Acres", result.stdout)
        self.assertNotIn("qrraion", result.stdout)
        metadata = Path(str(self.session) + ".inputs").read_text()
        self.assertIn("collateral_changes=/data/other/bitmap /data/other/l2r", metadata)

    def test_default_collateral_when_repository_is_outside_project_database(self):
        parent = self.root / "relocated"
        scripts = parent / "flow" / "scripts"
        scripts.mkdir(parents=True)
        collateral = parent / "NVLS28C_N2P_L2P_db" / "L2P_generation" / "input_collaterals"
        collateral.mkdir(parents=True)
        copied_script = scripts / "start_maskview.sh"
        shutil.copyfile(str(self.script), str(copied_script))
        self.script = copied_script
        result = self.run_setup(["", "", "CCF", "all", "", "", "", "", "", "", str(self.session), "", "y"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("collateral_root=" + str(collateral), Path(str(self.session) + ".inputs").read_text())

    def test_cancel_does_not_submit_or_write_inputs(self):
        result = self.run_setup(["", "", "Core", "core_bitmap", "", "", "", "", "", "", str(self.session), "", "n"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.arguments.exists())
        self.assertFalse(Path(str(self.session) + ".inputs").exists())

    def test_penang_site_and_confirmed_collateral_reuse(self):
        result = self.run_setup(["n", "Other NVL", "/layout/other", "Atom CMA", "cma_bitmap", "PG", "", "/data/shared",
                                 "n", "/pg/group", "/pg/Avalon.cshrc", "group1", str(self.session), "", "y"])
        self.assertEqual(result.returncode, 0, result.stderr)
        args = self.arguments.read_text(encoding="utf-8").splitlines()
        self.assertEqual(args[args.index("--site") + 1], "png")
        self.assertIn("User confirmed reuse", Path(str(self.session) + ".inputs").read_text())

    def test_relative_layout_is_rejected(self):
        result = self.run_setup(["n", "Other NVL", "relative/layout"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("absolute layout path", result.stderr)
        self.assertFalse(self.arguments.exists())

    def test_domain_and_array_are_required(self):
        for answers, message in ((["", "", ""], "domain"), (["", "", "CCF", ""], "bitmap")):
            result = self.run_setup(answers)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertFalse(self.arguments.exists())


if __name__ == "__main__":
    unittest.main()