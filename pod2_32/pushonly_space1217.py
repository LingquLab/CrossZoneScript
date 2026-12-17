"""Read disk/inode and task-directory usage after the saved JIT ENOSPC failure."""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

from preload_build import base, OPTS


NODE = r'''
import json,os,pathlib,shutil,subprocess as sp
root=pathlib.Path('/home/cyj/combine32-compare')
paths=[root/('pushonly1217-'+variant+suffix) for variant in ('original','fused','tokenmajor') for suffix in ('','-ep16-work')]
paths += [root/('pushonly1217-'+variant+'-ep16-work/jit/tmp') for variant in ('original','fused','tokenmajor')]
rows=[]
for path in paths:
 if not path.exists():rows.append(dict(path=str(path.relative_to(root)),exists=False));continue
 r=sp.run(['du','-sx','-B1',str(path)],capture_output=True,text=True,timeout=35)
 rows.append(dict(path=str(path.relative_to(root)),exists=True,bytes=int(r.stdout.split()[0]) if r.returncode==0 else None,du_exit=r.returncode))
v=os.statvfs(root);space=shutil.disk_usage(root)
image=pathlib.Path('/home/cyj/verified32-sentinel/run-image.sh').read_text()
print(json.dumps(dict(stage='PUSH_ONLY_DISK_STATE',disk=dict(total=space.total,used=space.used,free=space.free,
 available_inodes=v.f_favail,total_inodes=v.f_files),directories=rows,
 runtime_mentions_tmpfs='tmpfs' in image,runtime_mentions_overlay='overlay' in image,
 temporary_mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()))),flush=True)
'''


def main():
    root = Path('D:/1-code/261209_mega/profiling/1217_pushonly_ep16')
    nodes = json.loads((root / 'progress.json').read_text(encoding='utf-8-sig'))['nodes']
    program = 'import concurrent.futures as cf,json,shlex,subprocess as sp\n'
    program += 'opts=' + repr(OPTS) + '\nsource=' + repr(NODE) + '\nnodes=' + repr(nodes) + '\n'
    program += '''def one(node):
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(source)],capture_output=True,text=True,timeout=350)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 if r.returncode==0 and len(rows)==1:return dict(node=node,**rows[0])
 return dict(node=node,stage='SPACE_QUERY_FAILED',exit_code=r.returncode,errors=[line[:180] for line in r.stderr.splitlines() if 'Error' in line][-3:])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,nodes))
print(json.dumps(dict(stage='PUSH_ONLY_SPACE_DIAGNOSIS',tests_reexecuted=False,nodes=rows)))
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=program, capture_output=True, text=True, timeout=380)
    (root / 'space-diagnosis1217.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    assert result.returncode == 0, 'SPACE_QUERY_RELAY_FAILED'
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1
    encoded = json.dumps(rows[0], separators=(',', ':'))
    assert len(encoded.encode('utf-8')) < 16000
    print(encoded, flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('PUSH_ONLY_SPACE_ERROR ' + type(error).__name__ + ': ' + str(error)[:240], file=sys.stderr)
        raise SystemExit(1)
