"""The benchmarks must give the same data every time, or their numbers say nothing about a change."""
import importlib.util
import os
import subprocess
import sys
import unittest


@unittest.skipUnless(importlib.util.find_spec("faker"), "needs the group bench")
class BenchTests(unittest.TestCase):
    def test_the_same_people_in_every_run(self):
        code = "import hashlib; from bench.sessions import make; print(hashlib.sha256(repr([[d.text for d in docs] for docs in make(8, 1)]).encode()).hexdigest())"
        runs = {subprocess.run([sys.executable, "-c", code], env=os.environ | {"PYTHONHASHSEED": str(n)}, capture_output=True, text=True, check=True).stdout for n in (1, 2, 3)}
        self.assertEqual(len(runs), 1)


if __name__ == "__main__":
    unittest.main()
