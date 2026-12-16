"""在65–68中选两台空闲节点；只做修复版EP16冷启动正确性回归。"""
import json
from pathlib import Path, PurePosixPath
import shlex
import subprocess as sp
import sys
import tarfile

from node_sentinel_cachefix import PIN
from preload_build import base, OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_sentinel_correctness/cachefix-ep16')
REMOTE = PurePosixPath('/home/cyj/combine32-compare/tilexr1216/correctness/cachefix-ep16/recipe')
FILES = ('node_sentinel_cachefix_ep16.py', 'node_tilexr1216_ep16.py',
         'tilexr1216_ep16_controller.py', 'node_sentinel_cachefix.py',
         'node_tilexr_reduce1216.py', 'node_build.py', 'node_case.py', 'make_bench.py',
         'controller.py', 'node_preload_diagnose.py', 'node_preload.py')


def relay(program, timeout, label):
    log = next(OUTPUT / f'{label}-{i:02d}.log' for i in range(1, 1000)
               if not (OUTPUT / f'{label}-{i:02d}.log').exists())
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
        input=program, capture_output=True, text=True, timeout=timeout)
    log.write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        print(json.dumps(row, separators=(',', ':')), flush=True)
    if result.returncode:
        print('CACHEFIX_EP16_RELAY_FAILED ' + label + ': see ' + log.name + '; ' + result.stderr[-1200:], file=sys.stderr)
    return result.returncode, rows


def setup():
    bundle = OUTPUT / 'recipe.tar'
    with tarfile.open(bundle, 'w') as tar:
        for name in FILES:
            tar.add(Path(__file__).with_name(name), arcname=name)
    extract = 'import pathlib,sys,tarfile\nroot=pathlib.Path(' + repr(str(REMOTE)) + ')\nroot.mkdir(parents=True,exist_ok=True)\n'
    extract += 'with tarfile.open(fileobj=sys.stdin.buffer,mode="r|") as tar:\n for member in tar:\n  assert member.isfile() and member.name in ' + repr(FILES) + '\n  data=tar.extractfile(member).read()\n  path=root/member.name\n  assert not path.exists() or path.read_bytes()==data,"IMMUTABLE_EP16_RECIPE_MISMATCH"\n  if not path.exists():path.write_bytes(data)\n'
    with bundle.open('rb') as stream:
        transfer = sp.run([*base(), 'python3 -c ' + shlex.quote(extract)],
            stdin=stream, capture_output=True, timeout=120)
    assert transfer.returncode == 0, 'CACHEFIX_EP16_RECIPE_TRANSFER_FAILED'
    with bundle.open('rb') as stream:
        transfer = sp.run([*base(), 'cat > ' + str(REMOTE / 'recipe.tar')],
            stdin=stream, capture_output=True, timeout=120)
    assert transfer.returncode == 0, 'CACHEFIX_EP16_ARCHIVE_TRANSFER_FAILED'
    program = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program += 'recipe=' + repr(str(REMOTE)) + '\nopts=' + repr(OPTS) + '\nextract=' + repr(extract) + '\n'
    program += '''def one(node):
 command='python3 -c '+shlex.quote(extract)+' && python3 '+recipe+'/node_sentinel_cachefix_ep16.py --prepare'
 with (pathlib.Path(recipe)/'recipe.tar').open('rb') as stream:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=stream,capture_output=True,timeout=100)
 out=result.stdout.decode(errors='replace');err=result.stderr.decode(errors='replace')
 (pathlib.Path(recipe)/('prepare-node'+str(node)+'.log')).write_text(out+'\\n'+err)
 rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=result.returncode,evidence=rows[-1:],errors=err[-350:] if result.returncode else '')
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='SENTINEL_CACHEFIX_EP16_PREPARED',nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0].get('stage')=='SENTINEL_CACHEFIX_EP16_READY' for row in rows) else 1)
'''
    code, rows = relay(program, 150, 'prepare')
    if code:
        return code
    assert len(rows) == 1 and all(row['evidence'][0]['revision'] == PIN for row in rows[0]['nodes'])
    (OUTPUT / 'prepare-receipt.json').write_text(json.dumps(rows[0], indent=2), encoding='utf-8')
    return 0


def run():
    program = 'import concurrent.futures as cf,json,pathlib,shlex,sys\n'
    program += 'recipe=' + repr(str(REMOTE)) + '\npin=' + repr(PIN) + '\n'
    program += '''sys.path.insert(0,recipe)
import controller
import tilexr1216_ep16_controller as pair_controller
root=pathlib.Path('/home/cyj/combine32-compare/tilexr1216/correctness/cachefix-ep16/reports')
root.mkdir(parents=True,exist_ok=True)
pair_controller.REPORT=root
assert pathlib.Path('/home/cyj/combine32-compare/tilexr1216/PERFORMANCE.PAUSED').is_file()
selection=root/'nodes.json'
selected=json.loads(selection.read_text()) if selection.exists() else None
completed=[]
for repeat in (1,2):
 result_file=root/('cold'+str(repeat)+'-results.json')
 if result_file.exists():
  rows=json.loads(result_file.read_text())
  assert len(rows)==2 and selected and [row['node'] for row in rows]==selected
  assert all(row['revision']==pin for row in rows)
 else:
  started=root/('cold'+str(repeat)+'-started.json')
  assert not started.exists(),'EXISTING_EP16_START_REQUIRES_READ_ONLY_RECOVERY'
  for attempt in range(5 if not completed else 1):
   pair,states=pair_controller.wait_pair(selected,120)
   if pair:break
  if pair is None:
   print(json.dumps(dict(stage='SENTINEL_CACHEFIX_EP16_WAITING',next_repeat=repeat,nodes=states,selected_nodes=selected,completed_runs=len(completed),performance='PAUSED')),flush=True)
   raise SystemExit(0)
  if selected is None:
   selected=pair
   selection.write_text(json.dumps(selected))
   print(json.dumps(dict(stage='SENTINEL_CACHEFIX_EP16_NODES_SELECTED',nodes=selected)),flush=True)
  case='sentinel-16p-bs256-tilexr1216-cachefix-cold'+str(repeat)+'-mte'
  started.write_text(json.dumps(dict(revision=pin,case=case,nodes=selected)))
  def one(node):
   config=dict(case=case,variant='sentinel',phase='correctness',bs=256,backend='mte',
    nodes=selected,rank=selected.index(node),master='7.248.102.'+str(selected[0]),port=63480+repeat,domain=2480+repeat)
   command='python3 '+recipe+'/node_sentinel_cachefix_ep16.py --config-json '+shlex.quote(json.dumps(config))
   code,out,err=controller.remote(node,command)
   (root/('cold'+str(repeat)+'-node'+str(node)+'.log')).write_text(out+'\\n'+err)
   parsed=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
   if len(parsed)!=1:return dict(node=node,status='EXECUTION_ERROR',exit_code=code or 1,detail=err[-350:])
   assert parsed[0]['exit_code']==code,'EP16_NODE_EXIT_RECEIPT_MISMATCH'
   return dict(parsed[0],node=node)
  with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,selected))
  result_file.write_text(json.dumps(rows,indent=2))
 print(json.dumps(dict(stage='SENTINEL_CACHEFIX_EP16_RESULTS',repeat=repeat,revision=pin,nodes=rows,performance='PAUSED')),flush=True)
 assert all(row.get('status')=='PASS' and row['exit_code']==0 and row.get('revision')==pin for row in rows),'CACHEFIX_EP16_CORRECTNESS_FAILED_'+json.dumps([row for row in rows if row.get('status')!='PASS'])[:1800]
 completed.append(repeat)
print(json.dumps(dict(stage='SENTINEL_CACHEFIX_EP16_COMPLETE',revision=pin,nodes=selected,fresh_process_runs=len(completed),
 ranks=16,warmups=0,checked_iterations_per_rank_per_run=4,banks=[0,1,0,1],total_rank_iteration_checks=128,
 output_mismatch=0,output_nan=0,tail_mismatch=0,phase_traces=0,performance='PAUSED')),flush=True)
'''
    code, rows = relay(program, 2150, 'run')
    if rows:
        (OUTPUT / 'correctness-results.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
    return code


if __name__ == '__main__':
    try:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        code = setup()
        raise SystemExit(code if code else run())
    except Exception as error:
        print('SENTINEL_CACHEFIX_EP16_ERROR ' + type(error).__name__ + ': ' + str(error)[:1800], file=sys.stderr)
        raise SystemExit(1)
