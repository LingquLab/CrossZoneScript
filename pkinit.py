from pkmap import prepare,p
import re
d=p.Path.cwd()/'runs/pktf2-owned/2/execution'
raw=(d/'stdout.log').read_text(errors='replace')
print('progress',p.json.loads((d/'execution.json').read_text(encoding='utf-8-sig')).get('status'),re.findall(r'extra_rebuilt_\d+|host-[0-9a-f]{8}Owned|build_s [0-9.]+',raw)[:5],raw.count('validated 32'))
print('compiler',re.findall(r'(?:fatal )?error: [^\n]{1,135}',raw)[:3])
with p.tempfile.TemporaryDirectory() as tmp:
    prepare(p.Path(tmp))
    p.sys.path.insert(0,tmp)
    import whjetty as w
    code="""import json,re
from pathlib import Path
d=Path('tilexr-9a272dx3')
j=json.loads((d/'controller/result.json').read_text())
phase=j['phases']['init']
rank=phase.get('7',{})
print('rank7',rank.get('status'),'reported',len(phase))
def classify(t):
    labels=['returned','failed','undefined symbol','cannot resolve','bad_alloc','socket','recv','send','closed','invalid','transport','permission','timeout','environment_error','unavailable','memory','mismatch','libtile','connection','bootstrap','UDMA','device','not found','errno','broken pipe','refused']
    return [x for x in labels if x.lower() in t.lower()],sorted(set(re.findall(r'(?:TileXR|aclrt|Hccl)[a-zA-Z0-9_]+|(?:returned|errno|code|ret)[ :=]+-?[0-9]+',t)))[:16]
print('error',classify(str(j.get('error',''))+str(rank.get('data',{}).get('message',''))))
for f in list((d/'ranks').rglob('*.log'))[:50]:
    if not re.search(r'(rank[-_]?0*7|worker[-_]?0*7)(?:[./_-]|$)',str(f)):continue
    text=f.read_text(errors='ignore')[-32000:]
    print('log',classify(text))
"""
    print(w.fetch(0,'cd '+w.root+' && python3 -c '+w.shlex.quote(code)).decode()[:1000])
