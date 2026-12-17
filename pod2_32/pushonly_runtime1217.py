"""Read image tmpfs configuration and memory capacity; never launch an image."""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

from preload_build import base, OPTS


NODE = r'''
import hashlib,json,pathlib,re,shlex,subprocess as sp
path=pathlib.Path('/home/cyj/verified32-sentinel/run-image.sh')
data=path.read_bytes();lines=data.decode().splitlines()
assert hashlib.sha256(data).hexdigest()=='8f319929a797e44a2dd14da1ef0bec9f1bcc756c0f5a5c73213b12ec57a06926','RUNTIME_IDENTITY'
selected=[]
for pattern,limit in ((r'overlay',2),(r'unshare',2),(r'^(stage|root|base|upper|work)=',2),(r'/dev/shm|bind.*(/home|/tmp)',2)):
 selected.extend(dict(line=index,text=line[:400]) for index,line in list(enumerate(lines,1)) if re.search(pattern,line,re.I))
 selected=list({row['line']:row for row in selected}.values())[:8]
memory={}
for line in pathlib.Path('/proc/meminfo').read_text().splitlines():
 key,_,value=line.partition(':')
 if key in ('MemTotal','MemAvailable','Shmem'):memory[key+'_bytes']=int(value.split()[0])*1024
probe="""import json,os,pathlib,shutil
rows=[]
for name in ('/','/tmp','/dev/shm','/home/cyj/combine32-compare/pushonly1217-fused-ep16-work/jit'):
 path=pathlib.Path(name)
 while not path.exists():path=path.parent
 space=shutil.disk_usage(path);v=os.statvfs(path)
 matches=[]
 for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines():
  fields=line.split();mount=fields[4];after=fields.index('-')
  if str(path)==mount or str(path).startswith(mount.rstrip('/')+'/'):matches.append((len(mount),mount,fields[after+1]))
 best=max(matches)
 rows.append(dict(requested=name,resolved=str(path.resolve()),filesystem=best[2],mountpoint=best[1],total=space.total,free=space.free,available_inodes=v.f_favail))
print(json.dumps(dict(stage='PUSH_ONLY_IMAGE_FILESYSTEMS',paths=rows)),flush=True)
"""
command='set -eo pipefail\nsource /home/cyj/verified32-sentinel/env.sh\npython3 -c '+shlex.quote(probe)
run=sp.run(['timeout','-k','10s','100s','bash',str(pathlib.Path('/home/cyj/verified32-sentinel/run-image.sh')),'/bin/bash','-c',command],capture_output=True,text=True,timeout=120)
probe_rows=[json.loads(line) for line in run.stdout.splitlines() if line.startswith('{')]
print(json.dumps(dict(stage='PUSH_ONLY_IMAGE_RUNTIME_STATE',runtime_sha256=hashlib.sha256(data).hexdigest(),
 runtime_size_bytes=len(data),memory=memory,configuration_lines=selected[:8] if __INCLUDE_LINES__ else [],
 image_probe_exit=run.returncode,image_probe=probe_rows,
 temporary_mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()))),flush=True)
'''


def main():
    root = Path('D:/1-code/261209_mega/profiling/1217_pushonly_ep16')
    nodes = json.loads((root / 'progress.json').read_text(encoding='utf-8-sig'))['nodes']
    program = 'import concurrent.futures as cf,json,shlex,subprocess as sp\n'
    program += 'opts=' + repr(OPTS) + '\nsource=' + repr(NODE) + '\nnodes=' + repr(nodes) + '\n'
    program += '''def one(node):
 code=source.replace('__INCLUDE_LINES__',str(node==nodes[-1]))
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=145)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 assert r.returncode==0 and len(rows)==1,'RUNTIME_QUERY_FAILED'
 return dict(node=node,**rows[0])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,nodes))
print(json.dumps(dict(stage='PUSH_ONLY_RUNTIME_DIAGNOSIS',tests_reexecuted=False,nodes=rows)))
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=program, capture_output=True, text=True, timeout=165)
    (root / 'runtime-filesystem-probe1217.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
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
