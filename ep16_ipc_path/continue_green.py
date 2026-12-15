"""Recover verified partial evidence, then execute a fresh multi-port-only run."""
from pathlib import Path
import subprocess
import sys

folder = Path(__file__).resolve().parent
for name in ["harvest_partial_green.py", "run_green.py"]:
    result = subprocess.run([sys.executable, str(folder / name)], timeout=1700)
    if result.returncode:
        sys.exit(result.returncode)
