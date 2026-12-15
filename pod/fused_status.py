import argparse,re,json
from pathlib import Path
from prepare import jump,REMOTE_PROBE_SOURCE
from diagnose import REMOTE
p=argparse.ArgumentParser()
p.add_argument('--args-file')
args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
assert re.fullmatch('dispatch-3a04090e-f[0-9]{2}',args['run'])
node=r"""
import json,re
from pathlib import Path
run=Path('/dev/shm/dispatch-3a04090e-825eb9fe3-fused01')/NAME
text=(run/'worker.log').read_text(errors='replace') if (run/'worker.log').is_file() else ''
lines=text.splitlines()
selected=[]
for line in lines:
    if re.search(r'(Error:|error:|AssertionError|RuntimeError|Exception:|Fatal|FATAL|Timeout|timed out|FAILED|[.]hpp:\d+|assert |[.]py", line)',line):
        clean=re.sub(r'\[rank\d+\]:\s*','',line)
        if clean not in selected:
            selected.append(clean[:220])
print(json.dumps(dict(node=INDEX,lines=len(lines),errors=selected[-10:],passed='PASS' in text,case='Dispatch=inline' in text,init='Initializing' in text,traces=len(list(run.rglob('rank*_timer.json'))))))
"""
prefix=REMOTE_PROBE_SOURCE.split('report = check_targets(parse_config_data(inventory), 8)')[0]
rows=jump(args,prefix+'NODE='+repr('NAME='+repr(args['run'])+'\n'+node)+'\n'+REMOTE,55)
seen=[]
for r in rows:
    errors=r.pop('errors',[])
    if errors and errors not in seen: seen.append(errors)
snapshot=jump(args,REMOTE_PROBE_SOURCE,85)
print(json.dumps(dict(run=args['run'],nodes=rows,errors=seen[:2],checked_at=snapshot['checked_at'],occupancy=snapshot['summary'])))
