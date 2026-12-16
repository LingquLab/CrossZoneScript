from pkmap import prepare,p
import re,concurrent.futures
d=p.Path.cwd()/'runs/pktf2-owned/1/execution'
raw=(d/'stdout.log').read_text(errors='replace')
print([l[:170] for l in raw.splitlines() if l.startswith(('candidate ','deployed ','build_s ','3 source')) or ' wall_s ' in l])
key,=re.findall(r'^candidate (host-[a-f0-9]{8}Owned)$',raw,re.M)
files=sorted(p.root.glob('host-*/host-*-'+key+'-*.py.log'),key=lambda f:f.stat().st_mtime)
if files:
    cache=files[-1].parent
    print('cache',cache.name)
    scores=cache/'owned.json'
    if scores.exists():print('completed',p.json.loads(scores.read_text()))
    for f in sorted(cache.glob('*.log'),key=lambda f:f.stat().st_mtime)[-2:]:
        t=f.read_text(errors='replace')
        print('local',[(j.get('stage'),j.get('idle'),j.get('exit')) for j in [p.json.loads(l) for l in t.splitlines() if l.startswith('{')]], re.findall(r'\w+Error|line [0-9]+',t)[-6:])
with p.tempfile.TemporaryDirectory() as tmp:
    prepare(p.Path(tmp))
    p.sys.path.insert(0,tmp)
    import whjetty as w
    def node(i):
        a=w.ns['cloud'](i,'hostname; npu-smi info; sha256sum '+w.root+'/'+key+'/lib/libtile-comm.so',capture_output=True,timeout=45)
        t=a.stdout.decode(errors='ignore')
        print(i,a.returncode,t.lower().count('no running processes'),t.count(' OK '),re.findall(r'^([0-9a-f]{64}) ',t,re.M),[x for x in ['refused','timed out','closed','broken pipe','verification failed'] if x in a.stderr.decode(errors='ignore').lower()])
    with concurrent.futures.ThreadPoolExecutor(4) as pool:list(pool.map(node,range(4)))
    code="""import json,re
from pathlib import Path
root=Path.cwd()
for f in sorted(root.glob('tilexr-*/controller.log'),key=lambda x:x.stat().st_mtime,reverse=True)[:3]:
    folder=f.parent
    if not any('KEY' in x.read_text(errors='ignore') for x in folder.glob('*.json')):continue
    result=folder/'controller/result.json'
    j=json.loads(result.read_text()) if result.is_file() else {}
    detail=f.read_text(errors='ignore')+str(j.get('error',''))
    print('diagnostic',folder.name,j.get('status'),list(j.get('phases',{})),len(j.get('event_batches',[])),[x for x in ['undefined symbol','not found','timeout','timed out','failed','mismatch','exited','unexpected','disconnect','init','release','permission','segmentation','abort','refused','closed','memory','rank set','environment_error'] if x in detail.lower()],re.findall(r'rank [0-9]+|exit code -?[0-9]+|status -?[0-9]+',detail)[-6:])
""".replace('KEY',key)
    print(w.fetch(0,'cd '+w.root+' && python3 -c '+w.shlex.quote(code)).decode()[:850])
