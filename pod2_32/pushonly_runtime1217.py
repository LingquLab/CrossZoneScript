"""Read image tmpfs configuration and memory capacity; never launch an image."""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

from preload_build import base, OPTS


NODE = r'''
import hashlib,json,pathlib,re
path=pathlib.Path('/home/cyj/verified32-sentinel/run-image.sh')
data=path.read_bytes();lines=data.decode().splitlines()
selected=[dict(line=index,text=line[:400]) for index,line in enumerate(lines,1)
 if re.search(r'tmpfs|size=|RAMDISK|OVERLAY_SIZE|--bind|--rbind',line,re.I)]
memory={}
for line in pathlib.Path('/proc/meminfo').read_text().splitlines():
 key,_,value=line.partition(':')
 if key in ('MemTotal','MemAvailable','Shmem'):memory[key+'_bytes']=int(value.split()[0])*1024
print(json.dumps(dict(stage='PUSH_ONLY_IMAGE_RUNTIME_STATE',runtime_sha256=hashlib.sha256(data).hexdigest(),
 runtime_size_bytes=len(data),memory=memory,configuration_lines=selected[:8] if __INCLUDE_LINES__ else [],
 matching_configuration_lines=len(selected))),flush=True)
'''


def main():
    root = Path('D:/1-code/261209_mega/profiling/1217_pushonly_ep16')
    nodes = json.loads((root / 'progress.json').read_text(encoding='utf-8-sig'))['nodes']
    program = 'import concurrent.futures as cf,json,shlex,subprocess as sp\n'
    program += 'opts=' + repr(OPTS) + '\nsource=' + repr(NODE) + '\nnodes=' + repr(nodes) + '\n'
    program += '''def one(node):
 code=source.replace('__INCLUDE_LINES__',str(node==nodes[-1]))
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=25)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 assert r.returncode==0 and len(rows)==1,'RUNTIME_QUERY_FAILED'
 return dict(node=node,**rows[0])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,nodes))
print(json.dumps(dict(stage='PUSH_ONLY_RUNTIME_DIAGNOSIS',tests_reexecuted=False,nodes=rows)))
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=program, capture_output=True, text=True, timeout=45)
    (root / 'runtime-diagnosis1217.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    assert result.returncode == 0, 'RUNTIME_QUERY_RELAY_FAILED'
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1
    print(json.dumps(rows[0], separators=(',', ':')), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('PUSH_ONLY_RUNTIME_ERROR ' + type(error).__name__ + ': ' + str(error)[:240], file=sys.stderr)
        raise SystemExit(1)
