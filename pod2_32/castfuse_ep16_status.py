"""只读汇总三版 EP16 的构建、用例进度和活动进程，不启动或重跑测试。"""
import datetime
import json
from pathlib import Path
import shlex
import subprocess as sp

from preload_build import base, OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_castfuse_ep16')

REMOTE = r'''import concurrent.futures as cf,datetime,json,pathlib,shlex,subprocess as sp
root=pathlib.Path('/home/cyj/combine32-compare')
report=root/'castfuse1216/ep16/reports/run01'
def saved(name,default):
 path=report/name
 return json.loads(path.read_text()) if path.is_file() else default
completed=saved('progress.json',[])
selected=saved('nodes.json',None)
idle=saved('idle.json',{})
tokens=('castfuse_ep16_controller.py','node_castfuse_ep16.py','node_castfuse_build.py')
process_source="""import json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare')
tokens=('castfuse_ep16_controller.py','node_castfuse_ep16.py','node_castfuse_build.py')
active=[]
for path in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
 try:
  args=path.read_bytes().split(bytes([0]))
  entry=next((token for token in tokens if any(item.endswith(token.encode()) for item in args)),None)
  if entry:active.append(dict(pid=int(path.parent.name),entry=entry))
 except OSError:pass
cases=[]
for folder in sorted(root.glob('*-16p-bs256-tilexr1216-castfuse-*')):
 for node_dir in sorted(folder.glob('node[01]')):
  end=node_dir/'exit'
  cases.append(dict(case=folder.name,node_rank=node_dir.name,
   exit=end.read_text().strip() if end.is_file() else None,
   rank_files=len(list(node_dir.glob('rank[0-9][0-9].json')))))
manifest=root/'sentinel-castfuse1216/ep32-build-source.json'
revision=json.loads(manifest.read_text()).get('original_revision') if manifest.is_file() else None
print(json.dumps(dict(processes=active,cases=cases,fused_revision=revision,
 library_exists=(root/'sentinel-castfuse1216/deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').is_file())))
"""
def one(node):
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),
  'python3 -c '+shlex.quote(process_source)],capture_output=True,text=True,timeout=35)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'NODE_STATUS_READ_FAILED'
 return dict(node=node,**rows[0])
with cf.ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,(65,66,67,68)))
failed=[]
for path in sorted(report.glob('*-results.json')):
 rows=json.loads(path.read_text())
 if any(row.get('status')!='PASS' for row in rows):
  failed.append(dict(case=path.name.removesuffix('-results.json'),
   nodes=[{key:row[key] for key in ('node','status','exit_code','process_exit','diagnostics') if key in row} for row in rows]))
print(json.dumps(dict(stage='CASTFUSE_EP16_REMOTE_STATUS',
 checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),selected_nodes=selected,
 completed_runs=len(completed),total_runs=15,
 completed=[{key:row[key] for key in ('case','variant','phase','repeat','revision','output_checked')} for row in completed],
 controller=saved('controller-state.json',None),idle_check={key:idle[key] for key in
  ('checked_at','candidate_nodes','ready','stable_seconds','nodes') if key in idle},
 failures=failed,nodes=nodes)),flush=True)
'''


def main():
    local = dict(stage='CASTFUSE_EP16_LOCAL_STATUS', root=str(OUTPUT), exists=OUTPUT.exists(),
        build_complete=(OUTPUT / 'build-receipt.json').is_file(),
        recipe_complete=(OUTPUT / 'setup-receipt.json').is_file())
    path = OUTPUT / 'summary.json'
    if path.is_file():
        summary = json.loads(path.read_text(encoding='utf-8'))
        local.update(performance=summary.get('performance', []),
            profiling_cases=len(summary.get('profiling', [])))
    logs = []
    for path in sorted(OUTPUT.glob('*relay*.log')) + sorted(OUTPUT.glob('benchmark-*.log')):
        rows = []
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            if line.startswith('{'):
                row = json.loads(line)
                rows.append({key:row[key] for key in
                    ('stage','case','variant','phase','error','detail','completed_runs') if key in row})
        logs.append(dict(file=path.name,events=rows[-4:]))
    local['saved_logs'] = logs[-5:]
    print(json.dumps(local), flush=True)
    program = 'opts=' + repr(OPTS) + '\n' + REMOTE
    compile(program, '<castfuse-read-only-status>', 'exec')
    result = sp.run([*base(), 'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=program, capture_output=True, text=True, timeout=55)
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert result.returncode == 0 and len(rows) == 1, 'CASTFUSE_REMOTE_STATUS_READ_FAILED'
    print(json.dumps(rows[0]), flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='CASTFUSE_STATUS_ERROR', error=type(error).__name__,
                              detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
