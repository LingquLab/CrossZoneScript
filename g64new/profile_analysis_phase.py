"""Validate and analyze existing captures; no new NPU sampling."""
from pathlib import Path
import subprocess,sys
for script in ['analyze_main_profiles.py','run_skew683.py','counter_capabilities.py']:
 subprocess.run([sys.executable,str(Path(__file__).parent/script),*sys.argv[1:]],check=True)
