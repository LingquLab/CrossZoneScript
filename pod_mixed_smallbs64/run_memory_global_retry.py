"""Safely hand over to all128 scheduling and preserve tmpfs evidence on durable storage."""
import json
import prepare_memory_global_retry as memory
import handoff_global_retry as handoff
from prepare import jump

RESULTS_PROBE=r'''import base64,io,json,os,pathlib,tarfile
folder=pathlib.Path(TASK_ROOT_VALUE)/'runtime/results';buffer=io.BytesIO();total=0;skipped=0
with tarfile.open(fileobj=buffer,mode='w:gz') as archive:
 for root,dirs,names in os.walk(folder,followlinks=False):
  dirs[:]=[d for d in dirs if not pathlib.Path(root,d).is_symlink()]
  for name in sorted(names,key=lambda n:not n.endswith('.json')):
   p=pathlib.Path(root,name)
   if p.is_symlink() or not p.is_file():continue
   size=p.stat().st_size
   if total+size>32*1024*1024:skipped+=1;continue
   archive.add(p,arcname=str(p.relative_to(folder)),recursive=False);total+=size
print(json.dumps(dict(data=base64.b64encode(buffer.getvalue()).decode(),source_bytes=total,skipped_files=skipped)))
'''

def archive_source():
 host='''import json,subprocess
p=subprocess.run(['docker','exec','-i',CONTAINER_VALUE,'python3','-B','-'],input=PROBE_VALUE,capture_output=True,text=True,timeout=30)
assert p.returncode==0,p.stderr[-700:]
print(p.stdout)
'''
 return '''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import base64,hashlib,json,pathlib,shutil,subprocess
root=pathlib.Path(MEMORY_ROOT_VALUE);stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
target=pathlib.Path('/home/hzy/test-runs/pr43-m128-global128-20261215-evidence')/stamp;target.mkdir(parents=True)
shutil.copytree(root,target/'bastion',symlinks=True)
ready=json.loads((root/'offline-state.json').read_text());hosts=list(dict.fromkeys(h for group in ready['prepared_groups'].values() for h in group))
probe=RESULTS_SOURCE.replace('TASK_ROOT_VALUE',repr(str(root)))
containers={n['host']:n['container'] for n in ready['nodes'] if n['pass_']}
def one(host):
 try:
  code=HOST_SOURCE.replace('CONTAINER_VALUE',repr(containers[host])).replace('PROBE_VALUE',repr(probe))
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=45);assert p.returncode==0,p.stderr[-500:]
  result=json.loads(p.stdout);data=base64.b64decode(result.pop('data'));path=target/(host+'-results.tar.gz');path.write_bytes(data)
  return dict(host=host,path=str(path),bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),**result)
 except Exception as exc:return dict(host=host,archive_failed=True,error=str(exc)[-600:])
with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,hosts))
result=dict(durable_evidence_root=str(target),nodes=nodes,tmpfs_retained=True,files_deleted=0)
(target/'archive-manifest.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''.replace('MEMORY_ROOT_VALUE',repr(memory.cfg.ROOT)).replace('RESULTS_SOURCE',repr(RESULTS_PROBE)).replace('HOST_SOURCE',repr(host))

if __name__=='__main__':
 result=None
 try:
  moved=jump(handoff.handoff_source(),720)
  (memory.setup.prepare.WORK/'handoff-result.json').write_text(json.dumps(moved,indent=2),encoding='utf-8')
  import run
  result=jump(run.source(),7400)
  (memory.setup.prepare.WORK/'mixed-campaign-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 finally:
  try:
   evidence=jump(archive_source(),160)
   (memory.setup.prepare.WORK/'durable-evidence.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
   if result is not None:result['durable_evidence']=evidence
  except Exception as exc:
   if result is not None:result['archive_error']=str(exc)[-900:]
 if result is not None:
  payload=json.dumps(result);assert len(payload.encode())<60000;print(payload)
 raise SystemExit(0 if result and result['pass_'] else 1)
