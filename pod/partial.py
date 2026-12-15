"""Recover validated completed epochs and compact diagnostics from interrupted r04. No NPU work."""
import argparse
import json
from pathlib import Path
from prepare import jump
from check_pod import REMOTE_PROBE_SOURCE

NODE=r"""
import hashlib,json,re,sys
from pathlib import Path
root=Path('/dev/shm/dispatch-3a04090e-70928a479-p01')
run=root/'dispatch-3a04090e-r04'
sys.path.insert(0,str(root/'src/tests/dispatch_comm'))
from metrics import summarize,distribution
from export_trace import trace_events
reports=[]
for file in sorted((run/'results').glob('epoch-*.json')):
    r=json.loads(file.read_text())
    assert r['metrics']==summarize(r['ranks'])
    assert r['epoch']==len(reports)+1
    reports.append(r)
retained=[r for r in reports if not r['warmup']]
assert retained
folder=run/'partial-perfetto'
folder.mkdir(exist_ok=True)
for r in retained:
    (folder/f"epoch-{r['epoch']:02}.json").write_text(
        json.dumps(trace_events(r['ranks'],r['epoch']),separators=(',',':')),encoding='utf-8')
selected=sorted(retained,key=lambda r:r['metrics']['clos_us'])[len(retained)//2]
base=min(r['entry'] for r in selected['ranks'])
times=[[r['rank'],r['error'],r['entry']-base,r['first']-base,r['last']-base,
        *[v-base for v in r['arrival']],*[v-base for v in r['ready']]] for r in selected['ranks']]
path=folder/f"epoch-{selected['epoch']:02}.json"
report=dict(status='PARTIAL_INTERRUPTED',verified_epochs=len(reports),retained=len(retained),
            metrics=distribution([r['metrics'] for r in retained]),epoch=selected['epoch'],
            trace=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            relative_ns=times,release_skew_cycles=selected['release_skew_cycles'])
(run/'partial-summary.json').write_text(json.dumps({k:v for k,v in report.items() if k!='relative_ns'},indent=2))
print(json.dumps(report,separators=(',',':')))
"""
REMOTE=r"""
from pathlib import Path
base=Path('/tmp/dispatch-3a04090e/dispatch-3a04090e-r04')
diags=[]
for i in range(8):
    p=base/f'launch{i}.log'
    lines=p.read_text(errors='replace').splitlines()
    diags.append(dict(node=i,lines=[l[:300] for l in lines if
                  any(s in l for s in ['Traceback','Error','error:','rc','remaining','line '])][-10:]))
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=6',
                  'root@'+inventory['environments'][0]['host'],
                  'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],
                 input=NODE,text=True,capture_output=True,timeout=40)
assert p.returncode==0,p.stderr[-500:]
print(json.dumps(dict(controller=diags,partial=json.loads(p.stdout)),separators=(',',':')))
"""
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    prefix=REMOTE_PROBE_SOURCE.split('report = check_targets(parse_config_data(inventory), 8)')[0]
    print(json.dumps(jump(args,prefix+'NODE='+repr(NODE)+'\n'+REMOTE,60),separators=(',',':')))
