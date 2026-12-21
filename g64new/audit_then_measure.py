"""Audit existing green-local evidence, then reuse deployment for one serial scan."""
import subprocess,sys
from pathlib import Path
subprocess.run([sys.executable,str(Path(__file__).parent/'audit_clock.py'),*sys.argv[1:]],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),*sys.argv[1:]],check=True)
