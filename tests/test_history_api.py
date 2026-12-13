"""Standalone parser and monitor behavior on transient histories."""

import math
import tempfile
import unittest
from pathlib import Path

from su2live.history import HistoryError, read_history, read_history_tail
from su2live.monitor import Follower, Source, discover
from su2live.parser import History


class HistoryApiTests(unittest.TestCase):
    def test_incremental_partial_append_and_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.csv"
            source = Source("P1", "primal", str(path), "generic")
            follower = Follower(source)
            path.write_text('"Inner_Iter","rms[Rho]","CL"\n0,-2,0.1\n1,-3,')
            self.assertTrue(follower.poll())
            self.assertEqual(follower.count, 1)
            self.assertFalse(follower.poll())
            with path.open("a") as stream:
                stream.write("0.2\n")
            self.assertTrue(follower.poll())
            self.assertEqual(follower.columns["CL"], [0.1, 0.2])
            with path.open("a") as stream:
                stream.write('"Inner_Iter","rms[Rho]","CL"\n0,-4,0.3\n')
            self.assertTrue(follower.poll())
            self.assertEqual(follower.columns["CL"], [0.3])
            self.assertEqual(follower.resets, 1)
            path.write_text('"Inner_Iter","rms[Rho]","CL"\n0,-5,0.4\n')
            self.assertTrue(follower.poll())
            self.assertEqual(follower.columns["CL"], [0.4])
            residuals = History(str(path))
            self.assertEqual(residuals.poll(), 1)
            path.write_text('"Inner_Iter","rms[Rho]","CL"\n0,-6,0.5\n')
            self.assertEqual(residuals.poll(), 1)
            self.assertEqual(residuals.cols["rms[Rho]"], [-6.0])

    def test_plain_directory_and_missing_cells(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history_adj_P1.csv"
            path.write_text('"Inner_Iter","rms[A_Rho]","CL"\n0,-3\n1,bad,0.2\n')
            sources = discover(folder)
            self.assertEqual([(s.stage, s.point) for s in sources], [("adjoint", "P1")])
            data = read_history(path)
            self.assertEqual(data["Inner_Iter"], [0.0, 1.0])
            self.assertTrue(math.isnan(data["CL"][0]))
            self.assertTrue(math.isnan(data["rms[A_Rho]"][1]))
            self.assertEqual(read_history_tail(path), (2, "rms[A_Rho]", None))

    def test_tecplot_and_rowless_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.dat"
            path.write_text(
                'TITLE = "SU2"\nVARIABLES = "Inner_Iter" "CD"\nZONE T="flow"\n0 0.1\n'
            )
            self.assertEqual(read_history(path)["CD"], [0.1])
            path.write_text('VARIABLES = "Inner_Iter" "CD"\n')
            with self.assertRaises(HistoryError):
                read_history(path)


if __name__ == "__main__":
    unittest.main()
