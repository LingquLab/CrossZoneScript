import json,subprocess
from pathlib import Path
from transport import find_ssh
prefix=find_ssh('90.90.93.79');root='/root/ubx-sixpeer-e5c3f2fc/scripts-full'
p=subprocess.run([*prefix,'mkdir '+root],capture_output=True,timeout=20);assert p.returncode==0
for name in ['health.py','remote_full.py']:
 p=subprocess.run([*prefix,'cat > '+root+'/'+name],input=Path(__file__).with_name(name).read_text(),text=True,capture_output=True,timeout=30);assert p.returncode==0
p=subprocess.run([*prefix,'python3 '+root+'/remote_full.py'],text=True,capture_output=True,timeout=11900)
Path('sixpeer-full.stdout').write_text(p.stdout);Path('sixpeer-full.stderr').write_text(p.stderr)
assert p.returncode==0,'Full matrix failed; inspect saved stage evidence without replay'
print(json.dumps(json.loads(p.stdout)))
