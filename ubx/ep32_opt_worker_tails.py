"""Read saved performance worker tails on one host; no workload or probe."""
import argparse
import json
import pathlib
import subprocess
from ep32_run_bounded_phase import REVISION
from ssh_login import is_selected_green, ssh_options

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
bs, index = args['bs'], args.get('host', 0)
assert type(bs) is int and bs in (32,64,128) and type(index) is int and index in (0,1)
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
plan = json.loads(pathlib.Path('ep32-rdma-clock-plan-'+REVISION[:12]+'.json').read_text())
assert plan['revision'] == REVISION
remote = r'''
import collections,json,pathlib,sys
root=pathlib.Path(sys.argv[1]);label=sys.argv[2];out=root/'results'/label
tails=[]
for path in sorted(out.glob('rank*/worker.log')):
 lines=path.read_text(errors='replace').splitlines()
 rows=path.with_name('rounds.jsonl')
 complete=0
 if rows.exists():
  for line in rows.read_text().splitlines():
   try:json.loads(line);complete+=1
   except json.JSONDecodeError:pass
 tails.append({'rank':path.parent.name,'lines':lines[-2:],'completed_rows':complete})
print(json.dumps({'exists':out.exists(),'logs':len(tails),'tails':tails}))
'''
host = ['90.90.93.86','90.90.93.83'][index]
p = subprocess.run(['ssh',*ssh_options(),'root@'+host,'python3','-',plan['root'],
                    plan['cases'][str(bs)]['label']+'-host'+str(index)],
                   input=remote.encode(),capture_output=True,timeout=35)
pathlib.Path('ep32-opt-worker-tails-'+str(bs)+'-'+str(index)+'.log').write_bytes(p.stdout+p.stderr)
assert p.returncode == 0
data = json.loads(p.stdout)
groups = {}
for row in data['tails']:
    text = ' / '.join(row['lines'])
    group = groups.setdefault(text, {'n':0,'rank':row['rank'],'completed_rows':row['completed_rows']})
    group['n'] += 1
summary = [{'rank':group['rank'],'n':group['n'],'completed_rows':group['completed_rows'],
            'tail':text[-100:]} for text,group in groups.items()]
output = json.dumps({'bs':bs,'host':index,'exists':data['exists'],'logs':data['logs'],'groups':summary[:2]},separators=(',',':'))
assert len(output.encode()) <= 500
print(output)
