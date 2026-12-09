"""Read-only progress of the active per-host transfer/build/ST journals."""
import concurrent.futures,json,pathlib,subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host'+SUFFIX+'-v1')
r={'host':'90.90.93.'+SUFFIX,'read_only':True,'journals':[]}
for rel in ['source-transfer-receipt.json','build-receipt.json','ll-st-bs32-m256-clock-v1/prepare-receipt.json','ll-st-bs32-m256-clock-v1/test-receipt.json']:
 p=root/rel
 if p.is_file():
  d=json.loads(p.read_text());row={'file':rel,**{k:d[k] for k in ['status','phase','device_launch','revision','exit_code','elapsed_seconds','error_type','error','started','launcher_pid','launcher_pgid','loaded_ranks'] if k in d}}
  if 'checks' in d:row['recent_checks']=d['checks'][-4:]
  for k in ['first_errors','sdk_errors']:
   if k in d:row[k]=d[k][:3]
  r['journals'].append(row)
for rel in ['source-v2.tar.gz','source-v2','wheels','ll-st-bs32-m256-clock-v1/runtime']:
 p=root/rel;r[rel]={'exists':p.exists(),'mtime':p.stat().st_mtime if p.exists() else None}
logs=[]
for p in sorted(root.glob('*.log')):
 if p.stat().st_size:logs.append({'file':p.name,'bytes':p.stat().st_size,'mtime':p.stat().st_mtime})
r['latest_logs']=sorted(logs,key=lambda x:x['mtime'],reverse=True)[:4]
print(json.dumps(r,separators=(',',':')))
'''
def inspect(host):
 code='SUFFIX='+repr(host.rsplit('.',1)[1])+'\n'+REMOTE
 p=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=50)
 pathlib.Path('progress-'+host+'.stdout.log').write_text(p.stdout,encoding='utf-8');pathlib.Path('progress-'+host+'.stderr.log').write_text(p.stderr,encoding='utf-8')
 return json.loads(p.stdout) if p.returncode==0 else {'host':host,'read_failed':True,'exit_code':p.returncode}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(inspect,['90.90.93.84','90.90.93.184']))
cache=None
for parent in [pathlib.Path.cwd(),*list(pathlib.Path.cwd().parents)[:8]]:
 candidate=parent/'ep16-source-transfer-a2c66dc-v2'
 if candidate.is_dir():cache=candidate;break
bridge={'cache_found':cache is not None}
if cache:
 bridge.update(manifest_exists=(cache/'manifest.json').is_file(),source_directories={name:(cache/name).is_dir() for name in ['candidate','deep_jit','fmt']},archive_bytes=(cache/'source-v2.tar.gz').stat().st_size if (cache/'source-v2.tar.gz').is_file() else 0)
 bridge['recent_logs']=[{'file':p.name,'bytes':p.stat().st_size,'mtime':p.stat().st_mtime} for p in sorted(cache.glob('*.stderr.log'),key=lambda p:p.stat().st_mtime,reverse=True)[:4]]
print(json.dumps({'bridge_source_transfer':bridge,'hosts':rows},separators=(',',':')))
assert all('journals' in r for r in rows),'Progress unavailable on one host; do not rerun active work'
