"""Clean only the eight user-authorized recorded reduce_scatter holders."""
import subprocess,json,os,shutil
from pathlib import Path
p=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(p) if p.exists() else shutil.which('ssh')
s=Path(__file__).with_name('cleanup_recorded_reduce_scatter79.py').read_bytes()
assert len(s)<32000
r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.79','python3 - takeover79-clean-recorded-56809-56816'],input=s,capture_output=True,timeout=180)
Path('cleanup-recorded.stdout').write_bytes(r.stdout);Path('cleanup-recorded.stderr').write_bytes(r.stderr)
assert len(r.stdout)<18000
print(json.dumps({'remote_exit':r.returncode,'result':json.loads(r.stdout) if r.stdout else None,'error':r.stderr.decode(errors='replace')[-600:]}))
raise SystemExit(r.returncode)
