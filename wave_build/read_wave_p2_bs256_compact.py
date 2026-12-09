"""Read P2 build, saved test state and current occupancy; never launch a test."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,subprocess
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host79-v1')
root=Path('/root/deepep-build-validation/ep16-wave-p2-first4-e95287b-host79-bs256-v1')
p=json.loads((build/'prepare-receipt.json').read_text())
s=json.loads((root/'benchmark-receipt.json').read_text())
a=s.get('active');exists=(Path('/proc')/str(a['pid'])).exists() if a else None
inventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.79','ssh':'local'}]}
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
v=json.loads(q.stdout)['environments'][0]
d=dict(read_only=True,device_launch=False,test_reexecuted=False,build_status=p['status'],build_checks=p['checks'],wheel_sha256=p['runtimes']['wave']['wheel_sha256'],benchmark=summarize(s,exists),occupancy=dict(status=v['status'],busy_or_unknown=[x['id'] for x in v['devices'] if x['state']!='idle']))
text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
code='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+CODE
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('p2-compact-read.stdout.log').write_text(q.stdout);Path('p2-compact-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read saved P2 state failed; do not replay the test'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
