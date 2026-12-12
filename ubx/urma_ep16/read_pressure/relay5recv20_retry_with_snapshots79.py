"""Run the authorized first post-reboot test with retained before/after snapshots."""
import argparse,json,subprocess,sys
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args()
here=Path(__file__).resolve().parent
work=Path.cwd()/'relay5recv20-retry-evidence';assert not work.exists();work.mkdir()
def execute(name,argv,timeout):
 r=subprocess.run(argv,capture_output=True,timeout=timeout)
 (work/(name+'.stdout')).write_bytes(r.stdout);(work/(name+'.stderr')).write_bytes(r.stderr)
 return r
cleanup=execute('cleanup',[sys.executable,str(here.parent/'cleanup_relay5recv20_retry_bridge79.py')],200)
if cleanup.returncode:
    print(json.dumps({'test_passed':False,'test_launched':False,'phase':'occupancy cleanup','receipt':json.loads(cleanup.stdout) if cleanup.stdout else None,'evidence':str(work)}))
    raise SystemExit(10)
snap=[sys.executable,str(here.parent/'environment_snapshot79.py')]
before=execute('before',snap,110)
assert before.returncode==0,'pre-test snapshot failed; test not launched'
b=json.loads(before.stdout);assert b['remote_exit']==0 and b['result']['boot_id']=='542c5757-b9ca-49fa-9fa0-88ca7e633ff6'
state=b['result']
if state['holders'] or any(d['pids'] or not d['valid'] for d in state['npu']) or state['scan_errors']:
    print(json.dumps({'test_passed':False,'test_launched':False,'phase':'pre-test occupancy','holders':state['holders'],'npu_busy':[d for d in state['npu'] if d['pids'] or not d['valid']],'evidence':str(work)}))
    raise SystemExit(10)
r=execute('test',[sys.executable,str(here/'relay5recv20_run79.py'),'--args-file',a.args_file],1350)
after=execute('after',snap,110)
row=json.loads(r.stdout)
row['environment_snapshots_green']=str(work)
row['snapshot_before_ok']=True;row['snapshot_after_ok']=after.returncode==0
text=json.dumps(row);assert len(text.encode())<14000
print(text)
raise SystemExit(r.returncode if r.returncode else after.returncode)
