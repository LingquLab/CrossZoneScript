"""Continue an admitted Direct tree. No source upload or build replay."""
import argparse
import json
from pathlib import Path
import subprocess
from transport import find_ssh

p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
a=json.loads(Path(p.parse_args().args_file).read_text())
assert set(a)=={'host','root','phase'} and a['host'] in ('90.90.93.81','90.90.93.188')
assert a['phase'] in ('full','bench')
assert a['root'].startswith('/root/deepep-build-validation/ubx-ep16-combine-direct-')
pref=find_ssh(a['host']);here=Path(__file__).resolve().parent
for name in ('remote_device.py','health.py','npu_smoke.py','reference.py','npu_bench.py','remote_bench.py'):
 result=subprocess.run([*pref,'cat > '+a['root']+'/scripts/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=30)
 assert result.returncode==0,'Continuation script upload failed'
script='remote_device.py' if a['phase']=='full' else 'remote_bench.py'
cmd='python3 '+a['root']+'/scripts/'+script+' '+a['root']+'/config.json'+(' full' if a['phase']=='full' else '')
r=subprocess.run([*pref,cmd],capture_output=True,text=True,timeout=1800)
Path('direct-'+a['phase']+'.saved-stdout.txt').write_text(r.stdout)
Path('direct-'+a['phase']+'.saved-stderr.txt').write_text(r.stderr)
assert r.returncode==0,'Continuation failed; read saved receipt without replay'
result=json.loads(r.stdout);assert result['status']=='PASS'
text=json.dumps(result,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3200;print(text)
