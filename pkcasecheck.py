from pkmap import prepare,p
import re
for task in ('medium','reverse'):
    d=p.Path.cwd()/('runs/pktf2-'+task+'/1/execution')
    lines=(d/'stdout.log').read_text(errors='replace').splitlines()
    print(task,p.json.loads((d/'execution.json').read_text(encoding='utf-8-sig')).get('status'),[l[:160] for l in lines if 'wall_s' in l][:5],flush=True)
    for l in lines:
        m=re.match(r'(?:medium|small repeat) (host-[a-f0-9]{8})',l)
        if not m:continue
        for f in (p.root/m[1]).glob('*.log'):
            for x in f.read_text(errors='replace').splitlines():
                if x.startswith('{'):
                    j=p.json.loads(x)
                    print(m[1],{k:j[k] for k in ['stage','exit','mib','kib','us','idle','validated_ranks'] if k in j})
with p.tempfile.TemporaryDirectory() as tmp:
    prepare(p.Path(tmp))
    p.sys.path.insert(0,tmp)
    import whjetty as w
    code=r"""import json,re
from pathlib import Path
for d in sorted(Path.cwd().glob('tilexr-*/case[0-9]*.json'),key=lambda f:f.stat().st_mtime,reverse=True)[:12]:
    try:spec=json.loads(d.read_text())
    except Exception:continue
    if not spec.get('id','').startswith('alltoall_full_32p_'):continue
    root=d.parent
    result=root/('controller'+d.stem[4:])/'result.json'
    log=root/'controller.log'
    j=json.loads(result.read_text()) if result.exists() else {}
    txt=str(j.get('error',''))+' '+(log.read_text(errors='replace')[-5000:] if log.exists() else '')
    keys=['environment_error','runtime_error','failed','unsupported','mismatch','not found','invalid','unexpected','exists','timeout','missing','permission','closed','not a directory','not empty','already','does not exist','case file','no such file','must be','is required','outside','output directory','not allowed','not installed','traceback']
    print(root.name,d.name,j.get('status'),list(j.get('phases',{}))[-3:],len(j.get('event_batches',[])),[x for x in keys if x in txt.lower()],re.findall(r'(?:rank [0-9]+|\w+Error|returned -?\d+|line \d+)',txt)[-6:])
"""
    print(w.fetch(0,'cd '+w.root+' && python3 -c '+w.shlex.quote(code)).decode()[:1700])
