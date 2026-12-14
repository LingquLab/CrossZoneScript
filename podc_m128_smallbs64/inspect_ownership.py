"""Read saved ownership proofs for the two aborted attempts; do not retry."""
import json
from pathlib import Path
import sys
import config
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

RUNS=['20261214T131604698613Z-m128-bs32-baseline-prestarted','20261214T132001203920Z-m128-bs32-baseline-prestarted']

if __name__=='__main__':
    host='''import json,pathlib
root=pathlib.Path(ROOT_VALUE);out=[]
for run in RUNS_VALUE:
 p=root/'results'/run/('host-node'+str(NODE_VALUE)+'-ownership-monitor.json')
 if not p.is_file():out.append(dict(run_id=run,monitor_missing=True));continue
 samples=json.loads(p.read_text());alerts=[s for s in samples if s.get('unknown_pids') or s.get('mapping_error')]
 selected=[]
 for s in alerts[:1]:
  entry={k:s.get(k) for k in ['observed_at_utc','counts','own_pids','unknown_pids','supervisor_host_identity','mapping_error']}
  entry['unknown_proofs']=[proof for proof in s.get('proofs',[]) if proof['classification']=='unknown'][:2]
  entry['own_proofs']=[proof for proof in s.get('proofs',[]) if proof['classification']=='own'][:1]
  selected.append(entry)
 out.append(dict(run_id=run,sample_count=len(samples),alerts=selected))
print(json.dumps(out))
'''.replace('ROOT_VALUE',repr(config.ROOT+'/runtime')).replace('RUNS_VALUE',repr(RUNS))
    code='''from concurrent.futures import ThreadPoolExecutor
import json,subprocess
def one(pair):
 node,host=pair
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=HOST_CODE.replace('NODE_VALUE',str(node)),capture_output=True,text=True,timeout=30)
 assert p.returncode==0,p.stderr[-700:]
 return dict(host=host,evidence=json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,enumerate(HOSTS_VALUE)))
print(json.dumps(dict(read_only=True,test_relaunched=False,nodes=nodes)))
'''.replace('HOST_CODE',repr(host)).replace('HOSTS_VALUE',repr(config.HOSTS))
    out=jump(code,55);payload=json.dumps(out);assert len(payload.encode())<58000
    print(payload)
