"""Preserve IPC completion evidence before the independent HCCL cache experiment."""
from pathlib import Path
import subprocess
import sys

folder = Path(__file__).resolve().parent
for name in ["inspect_ipc_green.py", "run_green.py"]:
    result = subprocess.run([sys.executable, str(folder / name)], timeout=1650)
    if result.returncode:
        sys.exit(result.returncode)
