"""A newly authorized two-hour attempt; preserve all previous campaign evidence."""
import contextlib
import io
import json
from pathlib import Path
import mixed_config as cfg

PREVIOUS_ROOT=cfg.ROOT
cfg.ROOT='/home/hzy/test-runs/pr43-m128-mixedpods64-20261215'
import prepare
from prepare import jump

OLD_WORK=prepare.WORK
prepare.WORK=Path('D:/7_server_check/crose-zone/podc-m128-mixedpods64-20261215-948612e9')
prepare.TARGET_HOSTS=cfg.GROUPS['B32']+cfg.GROUPS['C32']
prepare.DEADLINE_ROOT=cfg.ROOT

def initialize_source():
    probe='''import json,pathlib
roots=ROOTS_VALUE;active=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(pathlib.Path(r)/'runtime'/name) in args for r in roots for name in ['worker.py','launch.py','lease.py']):active.append(int(p.name))
 except OSError:pass
print(json.dumps(dict(active_task_processes=active)))
'''.replace('ROOTS_VALUE',repr([PREVIOUS_ROOT,cfg.ROOT]))
    return '''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import json,pathlib,subprocess
root=pathlib.Path(NEW_ROOT);old=pathlib.Path(OLD_ROOT)
assert not root.exists(),'New attempt directory already exists; inspect saved state before replay'
previous=json.loads((old/'benchmark-state.json').read_text())
assert previous['stage']=='campaign_deadline_reached','Previous campaign requires recovery first'
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
 except OSError:continue
 assert not any(str(pathlib.Path(r)/'runtime/campaign_server.py') in args for r in [str(root),str(old)]),'Previous/new controller active'
def one(host):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=PROCESS_PROBE,capture_output=True,text=True,timeout=25)
 assert p.returncode==0,p.stderr[-900:]
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
assert all(not n['active_task_processes'] for n in nodes),'Prior/new task processes still active'
now=datetime.now(timezone.utc);receipt=dict(started_at_utc=now.isoformat(),deadline_utc=(now+timedelta(seconds=7200)).isoformat(),total_seconds=7200,authorization='User requested another attempt on 2026-12-15',previous_root=str(old),cleanup_verified_nodes=nodes)
root.mkdir(parents=True)
with (root/'two-hour-campaign-once.json').open('x') as stream:json.dump(receipt,stream,indent=2)
print(json.dumps(receipt))
'''.replace('NEW_ROOT',repr(cfg.ROOT)).replace('OLD_ROOT',repr(PREVIOUS_ROOT)).replace('PROCESS_PROBE',repr(probe)).replace('HOSTS_VALUE',repr(prepare.TARGET_HOSTS))

def main():
    prepare.WORK.mkdir(parents=True,exist_ok=True)
    authorization=jump(initialize_source(),45)
    (prepare.WORK/'authorization.json').write_text(json.dumps(authorization,indent=2),encoding='utf-8')
    for name in ['environment-inventory.json','environment-inventory-b32.json']:
        (prepare.WORK/name).write_bytes((OLD_WORK/name).read_bytes())
    # Preparation includes exact current container identities, compiler/cache/import
    # checks and command deployment; it performs no NPU occupancy requests.
    with contextlib.redirect_stdout(io.StringIO()):code=prepare.main()
    if code:
        result=dict(stage='offline_preparation_failed',pass_=False,test_started=False,
                    authorization=authorization,offline=json.loads((prepare.WORK/'mixed-offline-state.json').read_text(encoding='utf-8')))
    else:
        import run
        result=jump(run.source(),7400)
        (prepare.WORK/'mixed-campaign-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    payload=json.dumps(result);assert len(payload.encode())<60000
    print(payload)
    return 0 if result['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
