import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import runpy
runpy.run_module("anonymizer.cli", run_name="__main__")
