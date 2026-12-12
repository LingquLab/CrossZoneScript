"""Build the pinned takeover candidate and retain detailed output on green."""
import argparse,json,subprocess,sys
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args()
r=subprocess.run([sys.executable,str(Path(__file__).with_name('stage.py')),'--args-file',a.args_file],capture_output=True,timeout=2400)
Path('takeover-build.stdout').write_bytes(r.stdout);Path('takeover-build.stderr').write_bytes(r.stderr)
print(json.dumps({'build_exit':r.returncode,'result':json.loads(r.stdout) if r.returncode==0 else None,'error':r.stderr.decode(errors='replace')[-1200:] if r.returncode else ''}))
raise SystemExit(r.returncode)
