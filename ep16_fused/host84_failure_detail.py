"""Read-only details from host84's previous EP16 run and NIC GIDs."""
import json
import subprocess

from transport import find_ssh


REMOTE = r'''
import json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host84-v1/ll-st-bs32-m256-clock-v1')
r={'read_only':True,'host':'90.90.93.84'}
for name in ['test.stderr.log','test.stdout.log','test-attempt2.stderr.log']:
 p=root/name
 if p.is_file():
  lines=p.read_text(errors='replace').splitlines()
  selected=[s[:400] for s in lines if re.search(r'RuntimeError:|AssertionError:|Process \d+ terminated|failed_phase|Error Code|device error|NPU function error|TCPStore|shmem_init|no such|not found',s,re.I)]
  r[name]={'bytes':p.stat().st_size,'findings':selected[-20:]}
for name in ['test-command.json','prepare-receipt.json']:
 p=root/name
 if p.is_file():
  d=json.loads(p.read_text());r[name]={k:d.get(k) for k in ['argv','exports','python','st_script_sha256','status','gid_index']}
r['gids']=[]
for i in range(8):
 p=pathlib.Path(f'/sys/class/infiniband/hrn5_{i}/ports/1/gids/1')
 r['gids'].append({'device':i,'gid1':p.read_text().strip() if p.is_file() else None})
print(json.dumps(r,separators=(',',':')))
'''


p = subprocess.run([*find_ssh('90.90.93.84'), 'python3 -'], input=REMOTE,
                   text=True, capture_output=True, timeout=90)
if p.returncode:
    raise RuntimeError('host84 failure detail failed: ' + p.stderr[-400:])
print(p.stdout.strip())
