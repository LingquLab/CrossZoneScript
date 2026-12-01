"""Prepare the pinned first-twelve candidate, then run its A/B pairs; stop on either failure."""
import json
from pathlib import Path
import subprocess
import sys

source=Path(__file__).parent
result=subprocess.run([sys.executable,str(source/'prepare.py')],capture_output=True,timeout=600)
Path('first12-prepare.stdout.log').write_bytes(result.stdout)
Path('first12-prepare.stderr.log').write_bytes(result.stderr)
if result.returncode:
    print(json.dumps({'phase':'prepare','exit':result.returncode,
                      'stdout':result.stdout.decode(errors='replace')[-1800:],
                      'stderr':result.stderr.decode(errors='replace')[-1000:]}))
    raise SystemExit(result.returncode)
subprocess.run([sys.executable,str(source/'run83.py')],check=True,timeout=880)
