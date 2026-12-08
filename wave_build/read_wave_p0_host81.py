"""Read the existing P0 compile receipt; no compilation or device launch."""
import runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-p0-82be525-host81-v1')
p=root/'prepare-receipt.json'
report=dict(read_only=True,device_launch=False,build_reexecuted=False,root_exists=root.exists())
if p.is_file():report['prepare']=json.loads(p.read_text())
print(json.dumps(report,separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('p0-read.stdout.log').write_text(q.stdout);Path('p0-read.stderr.log').write_text(q.stderr)
assert q.returncode==0 and len(q.stdout.encode())<24000
print(q.stdout.strip())
