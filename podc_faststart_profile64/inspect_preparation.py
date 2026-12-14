"""Read bounded offline failure evidence and running build identities; no retries."""
from pathlib import Path
import json
import sys

import config
sys.path.append(str(Path(__file__).parent.parent / 'podc_dataflag_compare'))
from transport import jump
from prepare_run import WORK

TASK = 'podc-faststart-a627e73-profile64-offline-prepare-20261214'

BUILD = r'''import json,pathlib
root=pathlib.Path(ROOT_VALUE);out={};active=[]
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdecimal():continue
 try:
  argv=(path/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/name) in argv for name in ['build_server.py','prepare_bastion.py']) or any(str(root) in arg for arg in argv) and any('bisheng' in arg for arg in argv):active.append(dict(pid=int(path.name),process=(path/'comm').read_text().strip()))
 except OSError:pass
out['active_preparation_processes']=active
for name in ['build-state.json','m128-prepare-result.json','faststart-prepare-result.json']:
 p=root/name
 if p.is_file():out[name]=json.loads(p.read_text())
errors=[]
for branch in ['m128','faststart']:
 folder=root/branch
 paths=[folder/'host-build.log',folder/'workspace-build.log',folder/'native-cache-key-build.log',*sorted((folder/'jit').glob('offline-*/build.log'))]
 for path in paths:
  if not path.is_file():continue
  with path.open('rb') as stream:
   stream.seek(max(0,path.stat().st_size-65536));lines=stream.read().decode(errors='replace').splitlines()
  matching=[line[-1000:] for line in lines if any(key in line.lower() for key in ['error:', 'fatal error', 'exception', 'traceback', 'no space', 'read-only'])]
  if matching:errors.append(dict(path=str(path),errors=matching[:4]))
out['first_build_errors']=errors[:6]
print(json.dumps(out))
'''


def source():
    return r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);out=dict(observed_at_utc=datetime.now(timezone.utc).isoformat());active=[]
for name in ['offline-state.json','build-state.json','deployment-state.json']:
 p=root/name
 if p.is_file():out[name]=json.loads(p.read_text())
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdecimal():continue
 try:
  argv=(path/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/name) in argv for name in ['build_server.py','prepare_bastion.py']):active.append(dict(pid=int(path.name),process=(path/'comm').read_text().strip()))
 except OSError:pass
out['active_preparation_processes']=active
def one(index):
 host='7.248.102.'+str(57+index)
 code='import os,json,subprocess\ns=os.statvfs("/home/hzy");out=dict(available_bytes=s.f_bavail*s.f_frsize,readonly=bool(s.f_flag&os.ST_RDONLY))\n'
 if index==0:
  code+='p=subprocess.run(["docker","exec","-i","deepep_test","python3","-B","-"],input='+repr(BUILD_VALUE)+',capture_output=True,text=True,timeout=20)\nout["container"]=json.loads(p.stdout) if p.returncode==0 else dict(query_failed=True,error_tail=p.stderr[-1000:])\n'
 code+='print(json.dumps(out))\n'
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=40)
  return dict(host=host,evidence=json.loads(p.stdout)) if p.returncode==0 else dict(host=host,query_failed=True,error_tail=p.stderr[-600:])
 except (ValueError,subprocess.TimeoutExpired) as exc:return dict(host=host,query_failed=True,error_type=type(exc).__name__)
with ThreadPoolExecutor(max_workers=8) as pool:out['nodes']=list(pool.map(one,range(8)))
print(json.dumps(out))
'''.replace('ROOT_VALUE', repr(config.ROOT)).replace('BUILD_VALUE', repr(BUILD.replace('ROOT_VALUE', repr(config.ROOT))))


def main():
    out = dict(stage='faststart_profile64_saved_offline_diagnostics', read_only=True,
               test_relaunched=False, npu_initialized=False)
    path = WORK / 'offline-state.json'
    if path.is_file():
        out['pc_saved_state'] = json.loads(path.read_text(encoding='utf-8'))
    out['saved'] = jump(source(), 65)
    runs = next((path for path in Path(__file__).resolve().parents if path.name == 'runs'), None)
    execution = runs / TASK / '1' / 'execution' if runs else None
    out['bridge_capture_files'] = []
    if execution and execution.is_dir():
        for path in execution.iterdir():
            if not path.is_file():continue
            row = dict(name=path.name, bytes=path.stat().st_size)
            if 'stderr' in path.name.lower():
                with path.open('rb') as stream:
                    stream.seek(max(0,path.stat().st_size-4000));row['tail']=stream.read().decode(errors='replace')
            out['bridge_capture_files'].append(row)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / 'preparation-diagnostics.json').write_text(json.dumps(out, indent=2), encoding='utf-8')
    payload=json.dumps(out);assert len(payload.encode())<60000
    print(payload)


if __name__ == '__main__':
    main()
