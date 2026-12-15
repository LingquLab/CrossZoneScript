import json,argparse,sys
from prepare import jump,HERE,REMOTE_PROBE_SOURCE
from pathlib import Path
p=argparse.ArgumentParser()
p.add_argument('--args-file')
a=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
assert a['root']=='/dev/shm/dispatch-3a04090e-825eb9fe3-fused01'
b=jump(a,REMOTE_PROBE_SOURCE,80)
assert len(b['nodes'])==8 and all(n['identity_verified'] for n in b['nodes'])
cfg=dict(root=a['root'],sha=a['sha'],manifest=a['manifest'],hosts=[n['host'] for n in b['nodes']])
s=(HERE/'deploy.py').read_text(encoding='utf-8').replace('src device.o','src v?t?.o').replace("'_dispatch_baseline'","'set_dry_run'").replace('if i:',"if i and remote(i,'test -d '+root+' && echo exists || echo new').strip()==b'new':")
r=jump(a,'cfg='+repr(cfg)+'\n'+s,260)
r.update(sha=a['sha'],before=b['summary'],checked_at=b['checked_at'],started=False)
ok=r['verified_nodes']==8
print(json.dumps(r),file=sys.stdout if ok else sys.stderr)
sys.exit(0 if ok else 1)
