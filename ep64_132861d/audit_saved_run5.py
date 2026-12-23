"""Read only completed case records. No NPU API, launch, or process changes."""
from pathlib import Path
import json,subprocess,shlex
here=Path(__file__).resolve().parent
rid='full5-132861d-20261223-090333'
d=Path(rid)
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
cases=[];gates=[]
for tokens in [256,1024]:
    if not (d/f'analysis-bs{tokens}.json').exists():continue
    plan=read(d/f'plan-bs{tokens}.json');nodes=read(d/f'nodes-bs{tokens}.json')
    assert plan['run_id']==rid and plan['tokens']==tokens
    assert len(nodes)==8 and all(n['result']['status']=='PASS' and n['result']['all_own_rank_processes_exited'] for n in nodes)
    w=plan['selected_workers'];assert w==[0,1,2,3,8,9,10,11]
    rows=[x for x in plan['gate']['workers'] if x['worker'] in w]
    assert len(rows)==8 and all(sorted(x['idle'])==list(range(8)) and not x['busy'] and not x['indeterminate'] and x['ssh_exit']==0 for x in rows)
    assert not plan['resource_locks_used'] and plan['gate']['utc']>=1798016525.2857995
    path=plan['configs'][0]['output'];assert path.endswith('/'+rid+'/bs'+str(tokens))
    cases.append(dict(path=path,tokens=tokens,workers=w));gates.append(plan['gate']['utc'])
assert cases
cfg=dict(root=plan['build']['root'],cases=cases)
remote=shlex.join(['python3','-',json.dumps(cfg,separators=(',',':'))])
cmd=['C:/Windows/System32/OpenSSH/ssh.exe','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-i',str(Path.home()/'.ssh/public_huabei3_fp8.pem'),'-p','32557','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',remote]
p=subprocess.run(cmd,input=(here/'audit_raw.py').read_bytes(),capture_output=True,timeout=165)
prefix='independent-audit-'+str(len(cases))
(d/(prefix+'.stdout')).write_bytes(p.stdout);(d/(prefix+'.stderr')).write_bytes(p.stderr)
assert p.returncode==0, [line[:220] for line in p.stderr.decode(errors='replace').splitlines() if line.startswith(('AssertionError','KeyError','ValueError','FileNotFoundError','  File '))][-6:]
rows=[json.loads(l.split('__AUDIT__',1)[1]) for l in p.stdout.decode(errors='replace').splitlines() if '__AUDIT__' in l];assert len(rows)==1
result=dict(scope='Independent raw profiler CSV reanalysis of completed cases only, no device replay',run_id=rid,terminal=read(d/'result.json')['status'] if (d/'result.json').exists() else None,controller=read(d/'status.json'),all_selected_idle_verified=True,gate_utc=gates,**rows[0])
(d/(prefix+'.json')).write_text(json.dumps(result,indent=2));print(json.dumps(result))
