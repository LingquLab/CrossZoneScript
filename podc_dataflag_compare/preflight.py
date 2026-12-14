"""Check original Pod-C test storage and pinned baseline without using NPUs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
from transport import rpc
from constants import COMMITS,HOSTS,CANN,ROOT

PROBE=r'''import os,pathlib,json,subprocess,hashlib
out=dict(read_only=True,npu_initialized=False,resources_reserved=False)
def space(path):
 p=pathlib.Path(path);s=os.statvfs(p)
 return dict(path=path,available_bytes=s.f_bavail*s.f_frsize,total_bytes=s.f_blocks*s.f_frsize,readonly=bool(s.f_flag&os.ST_RDONLY),available_inodes=s.f_favail)
out['host_storage']=space('/home/hzy')
p=subprocess.run(['docker','inspect','deepep_test'],capture_output=True,text=True,timeout=10)
assert p.returncode==0,'Existing deepep_test unavailable'
c=json.loads(p.stdout)[0];out['container']=dict(id=c['Id'],running=c['State']['Running'],network_mode=c['HostConfig']['NetworkMode'])
code=r"""import pathlib,json,hashlib,os,importlib.metadata
root=pathlib.Path('/home/hzy/test-runs/pr43-faststart-6ed077d-64p-retry-20261213/faststart');s=os.statvfs('/home/hzy')
out=dict(storage=dict(path='/home/hzy',available_bytes=s.f_bavail*s.f_frsize,total_bytes=s.f_blocks*s.f_frsize,readonly=bool(s.f_flag&os.ST_RDONLY),available_inodes=s.f_favail),baseline_exists=root.is_dir())
ready=root/'jit/prepared.json';manifest=root/'snapshot/source-manifest.json'
if ready.is_file() and manifest.is_file():
 r=json.loads(ready.read_text());m=json.loads(manifest.read_text());native=next((root/'snapshot/deep_gemm').glob('_C*.so'))
 out['baseline']=dict(commit=m['commit'],world=r['world'],batch_sizes=r['batch_sizes'],cache_entries=len(r['entries']),native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),native_matches=hashlib.sha256(native.read_bytes()).hexdigest()==r['extension_sha256'],all_cache_objects_match=all((root/'jit/cache'/e['entry']/'.committed').is_file() and hashlib.sha256((root/'jit/cache'/e['entry']/'kernel.o').read_bytes()).hexdigest()==e['sha256'] for e in r['entries']))
out['packages']={n:importlib.metadata.version(n) for n in ['torch','torch-npu','tilelang']}
out['cann_exists']=pathlib.Path('/usr/local/Ascend/cann-9.3.0.P257/set_env.sh').is_file()
print(json.dumps(out))
"""
p=subprocess.run(['docker','exec','deepep_test','python3','-B','-c',code],capture_output=True,text=True,timeout=30)
assert p.returncode==0,'Container CPU-only baseline check failed: '+p.stderr[-600:]
out['container_state']=json.loads(p.stdout);print(json.dumps(out))
'''


def main():
 def one(host):
  try:return dict(endpoint=host,evidence=rpc(host,PROBE,60))
  except Exception as exc:return dict(endpoint=host,error_type=type(exc).__name__,error=str(exc)[-600:])
 with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,HOSTS))
 print(json.dumps(dict(stage='podc_latest_dataflag_storage_baseline_preflight',commits=COMMITS,planned_root=ROOT,resource_wait_timeout_seconds=1800,resource_poll_interval_seconds=10,read_only=True,npu_initialized=False,resources_reserved=False,nodes=nodes,observed_at_utc=datetime.now(timezone.utc).isoformat())))
 return 0 if all('evidence' in n for n in nodes) else 1

if __name__=='__main__':raise SystemExit(main())
