"""Build and validate the two 128B-marker variants before any timing experiment."""
import json
import argparse
from pathlib import Path, PurePosixPath
import shlex
import subprocess as sp
import sys
import tarfile

from preload_build import base, download, OPTS, OUTPUT
from node_arrival128 import VARIANTS

REMOTE = PurePosixPath('/home/cyj/combine32-compare/routepreload1215/arrival128')
FILES = ('node_arrival128.py', 'node_preload.py', 'node_preload_diagnose.py', 'node_build.py', 'node_case.py', 'make_bench.py', 'controller.py')


def transfer():
    stage = OUTPUT / 'arrival128'
    stage.mkdir(exist_ok=True)
    bundle = stage / 'recipe.tar'
    archives = {}
    for variant, settings in VARIANTS.items():
        archives[variant] = download(settings['revision'], settings['branch'], stage / variant)
    names = list(FILES)
    with tarfile.open(bundle, 'w') as tar:
        for name in FILES: tar.add(Path(__file__).with_name(name), arcname=name)
        for variant, (archive, manifest) in archives.items():
            for file in (archive, manifest):
                name = variant + '/recipe/' + file.name
                tar.add(file, arcname=name)
                names.append(name)
    extract = 'import pathlib,sys,tarfile,shutil;root=pathlib.Path(' + repr(str(REMOTE)) + ');root.mkdir(parents=True,exist_ok=True)\n'
    extract += "with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for m in tar:\n  assert m.isfile() and m.name in " + repr(names) + "\n  p=root/m.name;p.parent.mkdir(parents=True,exist_ok=True)\n  with tar.extractfile(m) as src,p.open('wb') as dst:shutil.copyfileobj(src,dst)\n"
    with bundle.open('rb') as source:
        result = sp.run([*base(), 'python3 -c ' + shlex.quote(extract)], stdin=source, capture_output=True, timeout=120)
    assert result.returncode == 0, 'ARRIVAL128_BASTION_TRANSFER_FAILED'
    with bundle.open('rb') as source:
        result = sp.run([*base(), 'cat > ' + str(REMOTE / 'bundle.tar')], stdin=source, capture_output=True, timeout=120)
    assert result.returncode == 0, 'ARRIVAL128_RELAY_TRANSFER_FAILED'
    return extract, stage


def main(resume=False):
    if resume:
        extract, stage = None, OUTPUT / 'arrival128'
        assert stage.is_dir()
    else:
        extract, stage = transfer()
    remote = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp,sys\n'
    remote += 'recipe=' + repr(str(REMOTE)) + '\nextract=' + repr(extract) + '\nopts=' + repr(OPTS) + '\nresume=' + repr(resume) + '\n'
    remote += '''sys.path.insert(0,recipe)
import controller
root=pathlib.Path('/home/cyj/combine32-compare')
report=pathlib.Path(recipe)/'reports';report.mkdir(exist_ok=True)
def setup(node):
 command='python3 -c '+shlex.quote(extract)+' && python3 '+recipe+'/node_arrival128.py --build old128 && python3 '+recipe+'/node_arrival128.py --build new128'
 log=report/('node'+str(node)+'-build.log')
 with (pathlib.Path(recipe)/'bundle.tar').open('rb') as source,log.open('wb') as output:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=source,stdout=output,stderr=sp.STDOUT,timeout=1800)
 rows=[json.loads(line) for line in log.read_text(errors='replace').splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=result.returncode,evidence=rows[-4:])
if not resume:
 with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(setup,(65,66,67,68)))
 print(json.dumps(dict(stage='ARRIVAL128_BUILD_RESULTS',nodes=rows)),flush=True)
 if not all(row['exit_code']==0 and sum(r.get('stage')=='ARRIVAL128_NODE_READY' for r in row['evidence'])==2 for row in rows):raise SystemExit(1)
completed=[]
for sequence,variant in enumerate(('old128','new128'),1):
 case='sentinel-32p-bs256-routepreload1215-new-arrival128-'+variant+'-profile1-mte'
 states,ready=controller.wait_idle(1800,15,report/'idle-monitor.json',30)
 if not ready:
  print(json.dumps(dict(stage='ARRIVAL128_WAITING_FOR_IDLE',next_case=case,nodes=states)),flush=True)
  raise SystemExit(0)
 def one(node):
  config=dict(case=case,variant=variant,rank=node-65,bs=256,backend='mte',phase='profile',port=62720+sequence,domain=1910+sequence)
  command='python3 '+recipe+'/node_arrival128.py --config-json '+shlex.quote(json.dumps(config))
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=690)
  (report/(case+'-node'+str(node)+'.log')).write_text(result.stdout+'\\n'+result.stderr)
  rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
  assert len(rows)==1,'INVALID_ARRIVAL128_RECEIPT'
  return dict(node=node,**rows[0])
 with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
 (report/(case+'-results.json')).write_text(json.dumps(rows,indent=2))
 passed=all(row.get('status')=='PASS' and row['exit_code']==0 and row.get('checked_iterations_per_rank')==3 for row in rows)
 print(json.dumps(dict(stage='ARRIVAL128_CORRECTNESS',variant=variant,nodes=rows,all_pass=passed)),flush=True)
 if not passed:raise SystemExit(1)
 completed.append(dict(case=case,variant=variant,ranks=32,checked_iterations=3,marker_bytes=128,revision=rows[0]['revision']))
(report/'complete.json').write_text(json.dumps(completed,indent=2))
print(json.dumps(dict(stage='ARRIVAL128_VALIDATION_COMPLETE',cases=completed,performance_tests=0)),flush=True)
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=remote, capture_output=True, text=True, timeout=6900)
    for attempt in range(1,100):
        log = stage / f'validation-relay-{attempt:02d}.log'
        if not log.exists():
            log.write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
            break
    else:
        raise RuntimeError('ARRIVAL128_LOG_LIMIT')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows: print(json.dumps(row, separators=(',', ':')), flush=True)
    if result.returncode:
        messages = []
        for row in rows:
            for node in row.get('nodes', []):
                if node.get('exit_code'):
                    messages.append(str(node.get('node')) + ': ' + str(node.get('detail', node.get('diagnostics', node.get('evidence', []))))[:800])
        print('ARRIVAL128_VALIDATION_FAILED', '; '.join(messages)[:2500], file=sys.stderr)
    return result.returncode


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--resume', action='store_true')
    raise SystemExit(main(parser.parse_args().resume))
