"""Read only the failed case's saved log and identify its first Python boundary."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,re
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-p1-build-5137dd7-host79-v1/wave-source')
source=(root/'tests/ubx/test_combine.py').read_text().splitlines()
report={'read_only':True,'device_launch':False,'test_reexecuted':False,'boundary':source[362:369],'plogs':[]}
for name in ['plog-840694_20261209094502602.log','plog-840696_20261209094502613.log']:
 p=Path('/root/ascend/log/debug/plog')/name
 row={'file':name,'exists':p.is_file()}
 if p.is_file():
  with p.open('rb') as f: raw=f.read(4*1024*1024)
  lines=raw.decode('utf-8',errors='replace').splitlines()
  hits=[(i,l) for i,l in enumerate(lines) if re.search(r'\bERROR\b|\[ERROR\]|errCode|error code',l,re.I)]
  row.update(bytes=p.stat().st_size,truncated=p.stat().st_size>len(raw),error_count=len(hits),first_errors=[{'line':i+1,'text':l[:420]} for i,l in hits[:3]])
 report['plogs'].append(row)
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=120)
Path('p1-hccl-plog-read.stdout.log').write_text(q.stdout);Path('p1-hccl-plog-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Failed-case read did not complete; inspect saved diagnostic output'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
