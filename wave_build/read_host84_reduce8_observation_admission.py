"""Read existing Reduce8 diagnostic counters; no test replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json,subprocess
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1/reduce8-ready16-observation-v1')
s=json.loads((root/'receipt.json').read_text())
files=list((root/'bs256-w32-plain').glob('rank-*/bs-*-correctness.json'));records=[json.loads(p.read_text()) for p in files]
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.84',ssh='local')])),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
v=json.loads(q.stdout)['environments'][0]
prepared=json.loads((root/'profile-build/prepare-receipt.json').read_text())
print(json.dumps(dict(prepare_status=prepared['status'],prepare_checks=prepared.get('checks',[]),read_only=True,device_launch=False,test_reexecuted=False,status=s['status'],active=s.get('active'),correctness_files=len(files),exact_ranks=sum(r.get('correctness')=='PASS' for r in records),signed_replays=sorted({r.get('signed_replays',0) for r in records}),combine_versions=sorted({r.get('combine_version','') for r in records}),occupancy=dict(status=v['status'],busy_or_unknown=[d['id'] for d in v['devices'] if d.get('state')!='idle']))))
'''

if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=90)
 Path('reduce8-counters.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Saved counter read failed'
 assert len(q.stdout.encode())<=4096
 print(q.stdout.strip())
