"""Read occupancy, health and the failed SetDevice evidence on the four nodes."""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

from preload_build import base, OPTS


NODE = r'''
import concurrent.futures as cf,json,pathlib,re,subprocess as sp
def device(index):
 result=dict(device=index)
 for kind in ('proc-mem','health'):
  try:
   r=sp.run(['npu-smi','info','-t',kind,'-i',str(index)],capture_output=True,text=True,timeout=12)
   if kind=='proc-mem':
    result['occupancy']='busy' if re.search(r'Process id\s*:\s*\d+',r.stdout) else 'idle' if r.returncode==0 and 'No process in device.' in r.stdout else 'unknown'
   else:
    result['health_probe_exit']=r.returncode
    result['health_lines']=[line.strip()[:180] for line in r.stdout.splitlines() if re.search(r'health|error|not support|invalid',line,re.I)][:3]
  except sp.TimeoutExpired:
   result['occupancy' if kind=='proc-mem' else 'health_probe']='unknown'
 return result
with cf.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(device,range(8)))
root=pathlib.Path('/home/cyj/combine32-compare')
case='pr3-16p-bs256-tilexr1216-pushonly1217ram-original-r1-perf-mte'
evidence=[]
for path in sorted((root/case).glob('node*/run.log')):
 if path.stat().st_size>4000000:continue
 lines=path.read_text(errors='replace').splitlines()
 selected=[line[:350] for line in lines if re.search(r'507033|rtSetDevice|device retain|DeviceSetup|\b(?:EE|EZ)\d+|Inner Error|drv.*(?:fail|error)',line,re.I)]
 evidence.append(dict(node_rank=path.parent.name,device_errors=selected[:8]))
print(json.dumps(dict(stage='PUSH_ONLY_DEVICE_STATE',devices=devices,failed_initialization=evidence,
 temporary_mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()))),flush=True)
'''


def main():
    root = Path('D:/1-code/261209_mega/profiling/1217_pushonly_ram_ep16')
    program = 'import concurrent.futures as cf,json,shlex,subprocess as sp\n'
    program += 'opts=' + repr(OPTS) + '\nsource=' + repr(NODE) + '\n'
    program += '''def one(node):
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(source)],capture_output=True,text=True,timeout=70)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 if r.returncode==0 and len(rows)==1:return dict(node=node,**rows[0])
 return dict(node=node,stage='DEVICE_QUERY_FAILED',exit_code=r.returncode,errors=[line[:180] for line in r.stderr.splitlines() if 'Error' in line][-3:])
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='PUSH_ONLY_DEVICE_DIAGNOSIS',new_npu_tests=0,nodes=rows)))
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=program, capture_output=True, text=True, timeout=95)
    (root / 'device-diagnosis1217.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    assert result.returncode == 0, 'DEVICE_QUERY_RELAY_FAILED'
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1
    encoded = json.dumps(rows[0], separators=(',', ':'))
    assert len(encoded.encode('utf-8')) < 15000
    print(encoded, flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('PUSH_ONLY_DEVICE_ERROR ' + type(error).__name__ + ': ' + str(error)[:240], file=sys.stderr)
        raise SystemExit(1)
