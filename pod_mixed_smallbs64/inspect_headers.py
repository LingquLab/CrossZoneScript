"""Read cache include dependencies on one B node and the prepared C reference."""
import json
import mixed_config as cfg
from prepare import WORK,jump

PROBE=r'''import hashlib,json,pathlib,re
task=pathlib.Path(ARTIFACT_VALUE)/'m128';rows=[]
ready=json.loads((task/'jit/prepared.json').read_text())
for entry in ready['entries']:
 folder=task/'jit/cache'/entry['entry'];meta=json.loads((folder/'meta.json').read_text());config=meta['config'];visited=set();missing=[];resolved=[]
 def visit(code):
  for line in code.splitlines():
   match=re.match(r'^[ \t\f\v]*#[ \t\f\v]*include[ \t\f\v]*<([^>]+)>',line)
   if not match or not any(match[1].startswith(p) for p in config['include_prefixes']):continue
   name=match[1]
   if name in visited:continue
   visited.add(name);path=next((pathlib.Path(p)/name for p in config['include_dirs'] if (pathlib.Path(p)/name).is_file()),None)
   if path is None:missing.append(name);continue
   resolved.append(dict(name=name,path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest()));visit(path.read_bytes().decode())
 visit((folder/'kernel.asc').read_bytes().decode())
 rows.append(dict(entry=entry['entry'],include_dirs=[dict(path=p,exists=pathlib.Path(p).is_dir()) for p in config['include_dirs']],include_prefixes=config['include_prefixes'],missing=missing[:20],resolved_count=len(resolved),resolved=resolved[:4]))
print(json.dumps(dict(entries=rows)))
'''

if __name__=='__main__':
 probe=PROBE.replace('ARTIFACT_VALUE',repr(cfg.ARTIFACT_ROOT))
 host='''import json,subprocess
p=subprocess.run(['docker','exec','-i',CONTAINER_VALUE,'python3','-B','-'],input=PROBE_VALUE,capture_output=True,text=True,timeout=30);assert p.returncode==0,p.stderr[-1000:]
print(p.stdout)
'''.replace('PROBE_VALUE',repr(probe))
 code='''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,subprocess
def one(host):
 code=HOST_CODE.replace('CONTAINER_VALUE',repr(CONTAINERS_VALUE[host]))
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=45);assert p.returncode==0,p.stderr[-1200:]
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,['7.248.102.65','7.248.102.61']))
print(json.dumps(dict(read_only=True,npu_initialized=False,observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes)))
'''.replace('HOST_CODE',repr(host)).replace('CONTAINERS_VALUE',repr(cfg.CONTAINERS))
 result=jump(code,65)
 (WORK/'cache-header-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
