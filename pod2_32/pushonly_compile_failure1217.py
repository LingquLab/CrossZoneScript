"""Read the failed fused push-only compiler diagnostics without rerunning it."""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

from preload_build import base, OPTS


NODE = r'''
import json,pathlib,re
root=pathlib.Path('/home/cyj/combine32-compare')
case='sentinel-16p-bs256-tilexr1216-pushonly1217-fused-r0-correctness-mte'
node_rank=__NODE_RANK__
folder=root/case/('node'+str(node_rank))
files=[folder/'run.log',root/'logs'/(case+'-node'+str(node_rank)+'.log')]
logs=[]
for path in files:
 if not path.is_file():
  logs.append(dict(file=path.name,exists=False));continue
 assert path.stat().st_size<16000000,'FAILURE_LOG_SIZE_LIMIT'
 lines=path.read_text(errors='replace').splitlines()
 errors=[line[:450] for line in lines if re.search(r'(?:fatal\s+error:|\berror:|error\s+#\d+|static assertion failed|undefined reference)',line,re.I)]
 logs.append(dict(file=path.name,exists=True,bytes=path.stat().st_size,error_count=len(errors),compiler_errors=errors[:8]))
print(json.dumps(dict(stage='PUSH_ONLY_COMPILER_FAILURE',node_rank=node_rank,case=case,logs=logs,
 rank_record_files=len(list(folder.glob('rank[0-9][0-9].json'))),
 temporary_mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()))),flush=True)
'''


def main():
    root = Path('D:/1-code/261209_mega/profiling/1217_pushonly_ep16')
    progress = json.loads((root / 'progress.json').read_text(encoding='utf-8-sig'))
    nodes = progress['nodes']
    assert len(nodes) == 2 and all(node in (65, 66, 67, 68) for node in nodes)
    program = 'import concurrent.futures as cf,json,shlex,subprocess as sp\n'
    program += 'opts=' + repr(OPTS) + '\nsource=' + repr(NODE) + '\nnodes=' + repr(nodes) + '\n'
    program += '''def one(node):
 source_for_node=source.replace('__NODE_RANK__',str(nodes.index(node)))
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(source_for_node)],capture_output=True,text=True,timeout=45)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 if r.returncode==0 and len(rows)==1:return dict(node=node,**rows[0])
 return dict(node=node,stage='COMPILER_LOG_QUERY_FAILED',exit_code=r.returncode,stderr_lines=[line[:240] for line in r.stderr.splitlines() if 'Error' in line][-3:])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,nodes))
print(json.dumps(dict(stage='PUSH_ONLY_COMPILER_FAILURE_DIAGNOSIS',tests_reexecuted=False,nodes=rows)))
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=program, capture_output=True, text=True, timeout=65)
    (root / 'compiler-failure1217.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    assert result.returncode == 0, 'COMPILER_DIAGNOSIS_RELAY_FAILED'
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1
    encoded = json.dumps(rows[0], separators=(',', ':'))
    assert len(encoded.encode('utf-8')) < 18000
    print(encoded, flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('PUSH_ONLY_COMPILER_DIAGNOSIS_ERROR ' + type(error).__name__ + ': ' + str(error)[:240], file=sys.stderr)
        raise SystemExit(1)
