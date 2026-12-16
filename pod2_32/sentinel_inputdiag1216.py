"""绿区下载新版本诊断分支；只做构建和正确性定位，不运行性能采样。"""
import argparse
import json
from pathlib import Path,PurePosixPath
import shlex
import subprocess as sp
import sys
import tarfile

from node_sentinel_inputdiag import BASE,PIN,TARGET,CASE
from preload_build import base,download,OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1216_sentinel_correctness')
REMOTE=PurePosixPath('/home/cyj/combine32-compare/tilexr1216/correctness/recipe')
FILES=('node_sentinel_inputdiag.py','node_tilexr_reduce1216.py','node_build.py','node_case.py',
       'make_bench.py','controller.py','node_preload_diagnose.py','node_preload.py','native_trace.py')


def relay(command,source,timeout,label):
    log=next(OUTPUT/f'{label}-{i:02d}.log' for i in range(1,1000) if not (OUTPUT/f'{label}-{i:02d}.log').exists())
    result=sp.run([*base(),command],input=source,capture_output=True,text=True,timeout=timeout)
    log.write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:print(json.dumps(row,separators=(',',':')),flush=True)
    if result.returncode:print('INPUT_DIAGNOSTIC_RELAY_FAILED '+label+': see '+log.name,file=sys.stderr)
    return result.returncode,rows


def build():
    archive,manifest=download(PIN,'codex/megamoe-sentinel-correctness',OUTPUT)
    names=FILES+('candidate.tar','candidate-source.json')
    bundle=OUTPUT/'recipe.tar'
    with tarfile.open(bundle,'w') as tar:
        for name in FILES:tar.add(Path(__file__).with_name(name),arcname=name)
        tar.add(archive,arcname='candidate.tar');tar.add(manifest,arcname='candidate-source.json')
    extract='import pathlib,sys,tarfile,shutil\nroot=pathlib.Path('+repr(str(REMOTE))+')\nroot.mkdir(parents=True,exist_ok=True)\n'
    extract+='with tarfile.open(fileobj=sys.stdin.buffer,mode="r|") as tar:\n for member in tar:\n  assert member.isfile() and member.name in '+repr(names)+'\n  with tar.extractfile(member) as src,(root/member.name).open("wb") as dst:shutil.copyfileobj(src,dst)\n'
    with bundle.open('rb') as stream:
        result=sp.run([*base(),'python3 -c '+shlex.quote(extract)],stdin=stream,capture_output=True,timeout=120)
    assert result.returncode==0,'INPUT_DIAG_RECIPE_TRANSFER_FAILED'
    with bundle.open('rb') as stream:
        result=sp.run([*base(),'cat > '+str(REMOTE/'recipe.tar')],stdin=stream,capture_output=True,timeout=120)
    assert result.returncode==0,'INPUT_DIAG_ARCHIVE_TRANSFER_FAILED'
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program+='recipe='+repr(str(REMOTE))+'\nopts='+repr(OPTS)+'\nextract='+repr(extract)+'\n'
    program+='''def one(node):
 log=pathlib.Path(recipe)/('build-node'+str(node)+'.log')
 command='python3 -c '+shlex.quote(extract)+' && python3 '+recipe+'/node_sentinel_inputdiag.py --build'
 with (pathlib.Path(recipe)/'recipe.tar').open('rb') as stream,log.open('wb') as out:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=stream,stdout=out,stderr=sp.STDOUT,timeout=1100)
 text=log.read_text(errors='replace');rows=[json.loads(line) for line in text.splitlines() if line.startswith('{')]
 errors=[line[:300] for line in text.splitlines() if any(word in line for word in ('INPUT_DIAG_ERROR','fatal error:','error:','AssertionError'))]
 return dict(node=node,exit_code=result.returncode,evidence=rows[-3:],errors=errors[:3])
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='SENTINEL_INPUT_DIAG_BUILD',nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 and any(item.get('stage')=='SENTINEL_INPUT_DIAG_READY' for item in row['evidence']) for row in rows) else 1)
'''
    code,rows=relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),program,1150,'build')
    if code:return code
    assert len(rows)==1 and all(any(item.get('revision')==PIN and item.get('base')==BASE for item in row['evidence']) for row in rows[0]['nodes'])
    (OUTPUT/'build-receipt.json').write_text(json.dumps(rows[0],indent=2),encoding='utf-8')
    return 0


def run():
    saved=json.loads((OUTPUT/'build-receipt.json').read_text())
    assert len(saved['nodes'])==4 and all(row['exit_code']==0 for row in saved['nodes'])
    program='import concurrent.futures as cf,json,pathlib,shlex,sys\n'
    program+='recipe='+repr(str(REMOTE))+'\npin='+repr(PIN)+'\ncase='+repr(CASE)+'\n'
    program+='''sys.path.insert(0,recipe)
import controller
root=pathlib.Path('/home/cyj/combine32-compare/tilexr1216/correctness/reports/inputdiag1')
root.mkdir(parents=True,exist_ok=True)
assert pathlib.Path('/home/cyj/combine32-compare/tilexr1216/PERFORMANCE.PAUSED').is_file()
result_file=root/'results.json'
if result_file.exists():
 rows=json.loads(result_file.read_text())
 assert len(rows)==4 and all(row['revision']==pin for row in rows)
 print(json.dumps(dict(stage='SENTINEL_INPUT_DIAGNOSTIC_RESULTS',nodes=rows,reused=True)),flush=True)
 raise SystemExit(0)
started=root/'started.json'
assert not started.exists(),'EXISTING_DIAGNOSTIC_START_REQUIRES_READ_ONLY_RECOVERY'
for attempt in range(5):
 states,ready=controller.wait_idle(120,5,root/'idle.json',15)
 if ready or any(row['exit_code'] or 'unknown' in row.get('occupancy',{}).values() for row in states):break
if not ready:
 print(json.dumps(dict(stage='SENTINEL_INPUT_DIAGNOSTIC_WAITING',nodes=states,performance='PAUSED')),flush=True)
 raise SystemExit(0)
started.write_text(json.dumps(dict(case=case,revision=pin)))
def one(node):
 code,out,err=controller.remote(node,'python3 '+recipe+'/node_sentinel_inputdiag.py --node '+str(node))
 (root/('node'+str(node)+'.log')).write_text(out+'\\n'+err)
 parsed=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
 if code or len(parsed)!=1:return dict(node=node,execution='FAIL',error=err[-600:])
 return parsed[0]
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
assert len(rows)==4 and all(row.get('stage')=='SENTINEL_INPUT_DIAG_EVIDENCE' and row['revision']==pin for row in rows),'DIAGNOSTIC_NODE_EXECUTION_FAILED_'+json.dumps([row for row in rows if row.get('stage')!='SENTINEL_INPUT_DIAG_EVIDENCE'])[:1800]
result_file.write_text(json.dumps(rows,indent=2))
print(json.dumps(dict(stage='SENTINEL_INPUT_DIAGNOSTIC_RESULTS',nodes=rows,
 pre_vector_nan_observed=any(row['routes_with_sample_nan']>0 for row in rows),
 output_failure_reproduced=any(row['output_status']=='FAIL' for row in rows),performance='PAUSED')),flush=True)
'''
    code,rows=relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),program,1450,'run')
    if code:return code
    assert len(rows)==1 and rows[0]['stage'] in ('SENTINEL_INPUT_DIAGNOSTIC_WAITING','SENTINEL_INPUT_DIAGNOSTIC_RESULTS')
    if rows[0]['stage']=='SENTINEL_INPUT_DIAGNOSTIC_RESULTS':
        (OUTPUT/'input-diagnostic-results.json').write_text(json.dumps(rows[0],indent=2),encoding='utf-8')
    return 0


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path);args=parser.parse_args()
    params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<={'phase'}
    phase=params.get('phase','all');assert phase in ('all','build','run')
    OUTPUT.mkdir(parents=True,exist_ok=True)
    if phase in ('all','build'):
        code=build()
        if code or phase=='build':return code
    return run()


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print('SENTINEL_INPUT_DIAGNOSTIC_ERROR '+type(error).__name__+': '+str(error)[:1800],file=sys.stderr)
        raise SystemExit(1)
