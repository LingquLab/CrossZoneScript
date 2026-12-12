"""Return a bounded read-only communication resource snapshot from server79."""
import subprocess,json,os,shutil
from pathlib import Path
p=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
ssh=str(p) if p.exists() else shutil.which('ssh')
source=Path(__file__).with_name('environment_snapshot_remote79.py').read_bytes()
assert len(source)<32000
r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.79','python3 -'],input=source,capture_output=True,timeout=90)
Path('environment-snapshot.stdout').write_bytes(r.stdout);Path('environment-snapshot.stderr').write_bytes(r.stderr)
out={'remote_exit':r.returncode,'error':r.stderr.decode(errors='replace')[-700:] if r.returncode else ''}
if r.returncode==0 and len(r.stdout)<24000:out['result']=json.loads(r.stdout)
text=json.dumps(out);assert len(text.encode())<30000;print(text)
raise SystemExit(r.returncode)
