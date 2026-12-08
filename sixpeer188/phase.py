import json,subprocess
from pathlib import Path
from transport import find_ssh
phase='pair_fold-16384'
prefix=find_ssh('90.90.93.188');root='/root/ubx-sixpeer-e5c3f2fc/scripts-'+phase
p=subprocess.run([*prefix,'mkdir '+root],capture_output=True,timeout=20);assert p.returncode==0
for name in ['health.py','remote_phase.py']:
 p=subprocess.run([*prefix,'cat > '+root+'/'+name],input=Path(__file__).with_name(name).read_text(),text=True,capture_output=True,timeout=30);assert p.returncode==0
p=subprocess.run([*prefix,'python3 '+root+'/remote_phase.py'],text=True,capture_output=True,timeout=8300)
Path('sixpeer188-'+phase+'.stdout').write_text(p.stdout);Path('sixpeer188-'+phase+'.stderr').write_text(p.stderr)
assert p.returncode==0,'Phase failed; inspect saved index without replay'
print(json.dumps(json.loads(p.stdout)))
