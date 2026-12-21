"""Analyze only original retained i0..i3 captures; no new NPU work."""
from pathlib import Path
import subprocess,sys
for script in ['analyze_tight_profiles.py','run_tight_skew683.py','persist_tight_analysis.py']:
 subprocess.run([sys.executable,str(Path(__file__).parent/script),*sys.argv[1:]],check=True)
