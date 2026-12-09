"""Read saved per-host build/test progress and active process status; no replay."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
REMOTE=r'''
import json,time
from pathlib import Path
build=Path(BUILD_ROOT);result=dict(host=HOST,read_only=True,device_launch=False,build_exists=build.exists())
receipt=build/'prepare-receipt.json'
if receipt.is_file():
 r=json.loads(receipt.read_text());result['build']={k:r.get(k) for k in ('status','revision','phase','error_type','checks') if r.get(k) is not None}
 result['build']['updated_seconds_ago']=round(time.time()-receipt.stat().st_mtime,1)
root=build/('recovery-host-ab-v2' if (build/'recovery-host-ab-v2/receipt.json').is_file() else 'recovery-host-ab-v1');path=root/'receipt.json'
if path.is_file():
 r=json.loads(path.read_text());result['screen']={k:r.get(k) for k in ('status','completed','planned','phase','error_type','error') if r.get(k) is not None}
 result['screen']['updated_seconds_ago']=round(time.time()-path.stat().st_mtime,1)
 active=r.get('active')
 if active:
  p=Path('/proc')/str(active['pid']);result['screen']['active']=dict(active,process_exists=p.exists())
  try:result['screen']['active']['state']=(p/'stat').read_text().split()[2]
  except OSError:pass
 result['cases']=[{k:c.get(k) for k in ('bs','variant','probe','status','mean_us','p99_us','signed_replays','exit_code','first_errors') if c.get(k) is not None} for c in r.get('cases',[])]
 for c,original in zip(result['cases'],r.get('cases',[])):
  o=original.get('process_observation',{});c['observation_samples']=o.get('samples',original.get('observation_samples',0));c['unclassified_devices']=o.get('unclassified_devices',[]);c['unrecognized_devices']=o.get('unrecognized_devices',[])
else:result['screen_exists']=False
text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text)
'''
def read(host):
 build='/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1' if host.endswith('.84') else '/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-host188-build-v1'
 try:
  q=subprocess.run([*find_ssh(host),'python3 -'],input='HOST='+repr(host)+'\nBUILD_ROOT='+repr(build)+'\n'+REMOTE,capture_output=True,text=True,timeout=90)
  label=host.rsplit('.',1)[1];Path('ready16-live-'+label+'.stderr.log').write_text(q.stderr)
  assert q.returncode==0
  return json.loads(q.stdout)
 except Exception as exc:return dict(host=host,status='READ_FAILED',error_type=type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,['90.90.93.84','90.90.93.188']))
text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows),separators=(',',':'));assert len(text.encode())<=4096;print(text)
assert all(row.get('status')!='READ_FAILED' for row in rows),'Saved state read failed; do not repeat active tests'
