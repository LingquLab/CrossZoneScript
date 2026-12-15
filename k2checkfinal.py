import k2final as t
import json,traceback,shlex
from pathlib import Path
try:
    log=Path.cwd()/'k2-templates/host-aba30eb0/9.log'
    for l in log.read_text(errors='ignore').splitlines():
        if l.startswith('{'):
            row=json.loads(l)
            print('prior',list(row),{k:v for k,v in row.items() if k in ('stage','exit','code','returncode','categories')})
    diag="""import json,subprocess,re
from pathlib import Path
root=Path('/root/huabei3-alltoall-32p-55c9329a')
dirs=sorted((d for d in root.glob('tilexr-????????') if d.is_dir()),key=lambda x:x.stat().st_mtime,reverse=True)[:3]
for d in dirs:
 p=d/'controller/result.json'
 j=json.loads(p.read_text()) if p.is_file() else {}
 log=d/'controller.log'
 text=(log.read_text(errors='ignore')[-8000:] if log.is_file() else '')+str(j.get('error',''))
 print(json.dumps([d.name,j.get('status'),j.get('operator_result',{}).get('status'),j.get('failure_domain'),[x for x in ['mismatch','timed out','closed','timeout','ssh','broken pipe','refused','failed','error','unreachable','no space'] if x in text.lower()]]))"""
    for i in range(4):
        if i==0:
            out=t.call(0,'python3 -c '+shlex.quote(diag))
            for l in out.splitlines():
                if l.startswith(b'["tilexr-'):print('recent',json.loads(l))
        a=t.call(i,'npu-smi info; df -Pm '+t.root+' | tail -1 | awk '+shlex.quote('{print "freeMB",$4}')).decode(errors='ignore')
        idle=a.lower().count('no running processes')
        print('worker',i,idle,[l for l in a.splitlines() if l.startswith('freeMB')])
        assert idle==8
    t.main()
except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])
