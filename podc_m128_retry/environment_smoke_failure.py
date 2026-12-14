"""Read the failed run's abort evidence, correctness records and first worker errors."""
import ast,json
import prepare

CONTAINER=r'''import pathlib,json
folder=pathlib.Path(ROOT_VALUE)/'results'/RUN_VALUE;node=NODE_VALUE;rows=[]
for rank in range(node*8,(node+1)*8):
 p=folder/f'rank{rank:04d}.json'
 if p.is_file():
  r=json.loads(p.read_text());rows.append(dict(rank=rank,stage=r['stage'],correctness=r.get('correctness'),error_type=r.get('error_type'),error=(r.get('error') or '')[-2200:] if r.get('error_type') else None))
abort=folder/'abort-request.json';log=folder/('node'+str(node)+'-worker.log');errors=[]
if log.is_file():
 with log.open('rb') as stream:
  stream.seek(max(0,log.stat().st_size-128*1024));text=stream.read().decode(errors='replace')
 errors=[line[-450:] for line in text.splitlines() if any(k in line.lower() for k in ['runtimeerror','exception','error:','missed clock-align','calibration failed','timeout','507015','trap instruction'])][-6:]
print(json.dumps(dict(rows=rows,abort=json.loads(abort.read_text()) if abort.is_file() else None,worker_error_lines=errors)))
'''
NODE=r'''import pathlib,json,subprocess
root=pathlib.Path(ROOT_VALUE);run=RUN_VALUE;node=NODE_VALUE
p=root/'results'/run/('host-node'+str(node)+'-ownership-monitor.json');samples=json.loads(p.read_text()) if p.is_file() else []
interesting=[s for s in samples if s.get('unknown_pids') or s.get('mapping_error')]
def compact(s):
 out={k:s[k] for k in ['observed_at_utc','counts','own_pids','unknown_pids','mapping_error'] if k in s}
 out['unknown_proofs']=[proof for proof in s.get('proofs',[]) if proof.get('classification')!='own'][:2]
 return out
p=subprocess.run(['docker','exec','deepep_test','python3','-B','-c',CONTAINER_CODE],capture_output=True,text=True,timeout=20)
assert p.returncode==0,'Cannot read saved container records'
print(json.dumps(dict(ownership_alerts=[compact(s) for s in interesting[:2]],monitor_samples=len(samples),container=json.loads(p.stdout))))
'''


def source():
 node=NODE.replace('ROOT_VALUE',repr(prepare.ROOT)).replace('CONTAINER_CODE',repr(CONTAINER.replace('ROOT_VALUE',repr(prepare.ROOT))))
 remote='''import pathlib,json,subprocess
from concurrent.futures import ThreadPoolExecutor
root=pathlib.Path(ROOT_VALUE);state=json.loads((root/'environment-smoke-state.json').read_text());run=state['run_id'];template=NODE_TEMPLATE
assert run=='20261214T042720Z-m128-bs256-environment-smoke'
def one(node):
 host='7.248.102.'+str(57+node);code=template.replace('RUN_VALUE',repr(run)).replace('NODE_VALUE',str(node))
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=35)
 return dict(host=host,evidence=json.loads(p.stdout)) if p.returncode==0 else dict(host=host,query_failed=True,exit_code=p.returncode)
with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(8)))
print(json.dumps(dict(read_only=True,test_relaunched=False,run_id=run,nodes=rows)))
'''.replace('ROOT_VALUE',repr(prepare.ROOT)).replace('NODE_TEMPLATE',repr(node))
 ast.parse(remote);return remote


def main():
 result=prepare.jump(source(),65);payload=json.dumps(result);assert len(payload.encode())<60000
 (prepare.WORK/'environment-smoke-failure-evidence.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(payload)

if __name__=='__main__':main()
