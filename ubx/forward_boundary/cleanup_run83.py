"""Perform user-authorized NPU process cleanup on .83, then run the unchanged benchmark."""
import json
from pathlib import Path
import subprocess
import sys

cleanup=Path(__file__).with_name('remote_cleanup.py').read_bytes()
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.83','python3','-'],
                 input=cleanup,capture_output=True,timeout=130)
print(json.dumps({'cleanup_exit':p.returncode,'cleanup':p.stdout.decode(errors='replace')[-12000:],
                  'error':p.stderr.decode(errors='replace')[-1500:]}),flush=True)
if p.returncode:
    sys.exit(p.returncode)
p=subprocess.run([sys.executable,str(Path(__file__).with_name('run_uploaded.py'))],capture_output=True,timeout=750)
print(p.stdout.decode(errors='replace'),flush=True)
if p.stderr:
    print(json.dumps({'runner_error':p.stderr.decode(errors='replace')[-1500:]}))
sys.exit(p.returncode)
