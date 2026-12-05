"""Launch the same case on both hosts and preserve bounded execution receipts."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
state=json.loads(Path('single-active-state.json').read_text())
assert all(r['exit']==0 for r in state['results'])
bs=cfg['bs'];assert bs in (32,64,128,256)
attempt=cfg.get('attempt',1)
assert type(attempt) is int and attempt>=1
suffix='' if attempt==1 else f'-attempt{attempt}'
receipt=Path(f'single-bs{bs}{suffix}-execution.json')
assert not receipt.exists(),'Inspect existing receipt instead of replaying'
script=Path(__file__).with_name('remote_case.py').read_text()
remote='''. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
root=$1
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:${LD_LIBRARY_PATH:-}"
python3 - "$@" <<'REMOTE_PY'
'''+script+'\nREMOTE_PY\n'
record={'revision':state['revision'],'bs':bs,'status':'RUNNING','attempt':attempt,'hosts':state['hosts']}
receipt.write_text(json.dumps(record),encoding='utf-8')
def run(item):
    index,host=item;root=state['hosts'][host]['root']
    p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,
                      f'bash -s -- {root} {index} {bs} '+state['revision']],input=remote.encode('utf-8'),capture_output=True,timeout=850)
    Path(f'single-bs{bs}{suffix}-host{index}.stdout').write_bytes(p.stdout)
    Path(f'single-bs{bs}{suffix}-host{index}.stderr').write_bytes(p.stderr)
    return {'host':host,'exit':p.returncode,'summary':json.loads(p.stdout) if p.returncode==0 else {'error':p.stderr.decode('utf-8',errors='replace')[-500:]}}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results=list(pool.map(run,enumerate(('90.90.93.188','90.90.93.79'))))
record.update(status='EXITED',results=results)
receipt.write_text(json.dumps(record),encoding='utf-8')
if all(r['exit']==0 for r in results):
    Path(f'single-bs{bs}-success.json').write_text(json.dumps(record),encoding='utf-8')
print(json.dumps(record,separators=(',',':')))
assert all(r['exit']==0 for r in results),'Inspect saved case evidence before retrying'
