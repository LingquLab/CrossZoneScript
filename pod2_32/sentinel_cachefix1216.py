"""下载固定修复版本，在 32 张空闲卡上运行两次独立冷启动正确性测试。"""
import argparse
import json
from pathlib import Path, PurePosixPath
import shlex
import subprocess as sp
import sys
import tarfile

from node_sentinel_cachefix import BASE, PIN, TARGET
from preload_build import base, download, OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_sentinel_correctness/cachefix')
REMOTE = PurePosixPath('/home/cyj/combine32-compare/tilexr1216/correctness/cachefix/recipe')
FILES = ('node_sentinel_cachefix.py', 'node_tilexr_reduce1216.py', 'node_build.py', 'node_case.py',
         'make_bench.py', 'controller.py', 'node_preload_diagnose.py', 'node_preload.py')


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
        print('CACHEFIX_RELAY_FAILED ' + label + ': see ' + log.name + '; ' + result.stderr[-1200:], file=sys.stderr)
    return result.returncode, rows


def build():
    archive, manifest = download(PIN, 'codex/megamoe-sentinel-correctness', OUTPUT)
    names = FILES + ('candidate.tar', 'candidate-source.json')
    bundle = OUTPUT / 'recipe.tar'
    with tarfile.open(bundle, 'w') as tar:
        for name in FILES:
            tar.add(Path(__file__).with_name(name), arcname=name)
        tar.add(archive, arcname='candidate.tar')
        tar.add(manifest, arcname='candidate-source.json')
    extract = 'import pathlib,sys,tarfile\nroot=pathlib.Path(' + repr(str(REMOTE)) + ')\nroot.mkdir(parents=True,exist_ok=True)\n'
    extract += 'with tarfile.open(fileobj=sys.stdin.buffer,mode="r|") as tar:\n for member in tar:\n  assert member.isfile() and member.name in ' + repr(names) + '\n  data=tar.extractfile(member).read()\n  path=root/member.name\n  assert not path.exists() or path.read_bytes()==data,"IMMUTABLE_CACHEFIX_RECIPE_MISMATCH"\n  if not path.exists():path.write_bytes(data)\n'
    with bundle.open('rb') as stream:
        transferred = sp.run([*base(), 'python3 -c ' + shlex.quote(extract)],
            stdin=stream, capture_output=True, timeout=120)
    assert transferred.returncode == 0, 'CACHEFIX_RECIPE_TRANSFER_FAILED'
    with bundle.open('rb') as stream:
        transferred = sp.run([*base(), 'cat > ' + str(REMOTE / 'recipe.tar')],
            stdin=stream, capture_output=True, timeout=120)
    assert transferred.returncode == 0, 'CACHEFIX_ARCHIVE_TRANSFER_FAILED'
    program = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program += 'recipe=' + repr(str(REMOTE)) + '\nopts=' + repr(OPTS) + '\nextract=' + repr(extract) + '\n'
    program += '''def one(node):
 log=pathlib.Path(recipe)/('build-node'+str(node)+'.log')
 command='python3 -c '+shlex.quote(extract)+' && python3 '+recipe+'/node_sentinel_cachefix.py --build'
 with (pathlib.Path(recipe)/'recipe.tar').open('rb') as stream,log.open('ab') as out:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=stream,stdout=out,stderr=sp.STDOUT,timeout=1100)
 text=log.read_text(errors='replace')
 rows=[json.loads(line) for line in text.splitlines() if line.startswith('{')]
 errors=[line[:300] for line in text.splitlines() if any(word in line for word in ('CACHEFIX_ERROR','fatal error:','error:','AssertionError'))]
 return dict(node=node,exit_code=result.returncode,evidence=rows[-3:],errors=errors[:3])
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='SENTINEL_CACHEFIX_BUILD',nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 and any(item.get('stage')=='SENTINEL_CACHEFIX_READY' for item in row['evidence']) for row in rows) else 1)
'''
    code, rows = relay(program, 1150, 'build')
    if code:
        return code
    assert len(rows) == 1 and all(any(item.get('revision') == PIN and item.get('base') == BASE
        for item in row['evidence']) for row in rows[0]['nodes'])
    (OUTPUT / 'build-receipt.json').write_text(json.dumps(rows[0], indent=2), encoding='utf-8')
    return 0


def run():
    saved = json.loads((OUTPUT / 'build-receipt.json').read_text())
    assert len(saved['nodes']) == 4 and all(row['exit_code'] == 0 for row in saved['nodes'])
    program = 'import concurrent.futures as cf,json,pathlib,sys\n'
    program += 'recipe=' + repr(str(REMOTE)) + '\npin=' + repr(PIN) + '\n'
    program += '''sys.path.insert(0,recipe)
import controller
root=pathlib.Path('/home/cyj/combine32-compare/tilexr1216/correctness/cachefix/reports')
root.mkdir(parents=True,exist_ok=True)
assert pathlib.Path('/home/cyj/combine32-compare/tilexr1216/PERFORMANCE.PAUSED').is_file()
completed=[]
for repeat in (1,2):
 result_file=root/('cold'+str(repeat)+'-results.json')
 if result_file.exists():
  rows=json.loads(result_file.read_text())
  assert len(rows)==4 and all(row['revision']==pin and row['repeat']==repeat for row in rows)
 else:
  started=root/('cold'+str(repeat)+'-started.json')
  assert not started.exists(),'EXISTING_CACHEFIX_START_REQUIRES_READ_ONLY_RECOVERY'
  for attempt in range(5 if not completed else 1):
   states,ready=controller.wait_idle(120,5,root/'idle.json',15)
   if ready or any(row['exit_code'] or 'unknown' in row.get('occupancy',{}).values() for row in states):break
  if not ready:
   print(json.dumps(dict(stage='SENTINEL_CACHEFIX_WAITING',next_repeat=repeat,completed_runs=len(completed),nodes=states,performance='PAUSED')),flush=True)
   raise SystemExit(0)
  started.write_text(json.dumps(dict(repeat=repeat,revision=pin)))
  def one(node):
   code,out,err=controller.remote(node,'python3 '+recipe+'/node_sentinel_cachefix.py --node '+str(node)+' --repeat '+str(repeat))
   (root/('cold'+str(repeat)+'-node'+str(node)+'.log')).write_text(out+'\\n'+err)
   parsed=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
   if len(parsed)!=1:return dict(node=node,status='EXECUTION_ERROR',exit_code=code or 1,detail=err[-400:])
   assert parsed[0]['exit_code']==code,'NODE_EXIT_RECEIPT_MISMATCH'
   return parsed[0]
  with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
  result_file.write_text(json.dumps(rows,indent=2))
 print(json.dumps(dict(stage='SENTINEL_CACHEFIX_RESULTS',repeat=repeat,revision=pin,nodes=rows,performance='PAUSED')),flush=True)
 assert all(row.get('status')=='PASS' and row['exit_code']==0 and row.get('revision')==pin for row in rows),'CACHEFIX_CORRECTNESS_FAILED_'+json.dumps([row for row in rows if row.get('status')!='PASS'])[:1800]
 completed.append(repeat)
print(json.dumps(dict(stage='SENTINEL_CACHEFIX_COMPLETE',revision=pin,fresh_process_runs=len(completed),ranks=32,
 warmups=0,checked_iterations_per_rank_per_run=4,banks=[0,1,0,1],total_rank_iteration_checks=256,
 phase_traces=0,performance='PAUSED',output_mismatch=0,output_nan=0,tail_mismatch=0)),flush=True)
'''
    code, rows = relay(program, 2150, 'run')
    if rows:
        (OUTPUT / 'correctness-results.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
    return code


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    args = parser.parse_args()
    params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params) <= {'phase'}
    phase = params.get('phase', 'all')
    assert phase in ('all', 'build', 'run')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if phase in ('all', 'build'):
        code = build()
        if code or phase == 'build':
            return code
    return run()


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('SENTINEL_CACHEFIX_ERROR ' + type(error).__name__ + ': ' + str(error)[:1800], file=sys.stderr)
        raise SystemExit(1)
