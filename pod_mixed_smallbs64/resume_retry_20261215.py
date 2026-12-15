"""Recover offline preparation using four complete Pod C hosts; keep existing deadline."""
import contextlib
import io
import json
import retry_20261215 as retry
from prepare import WORK,jump

cfg=retry.cfg
cfg.GROUPS['C32']=['7.248.102.'+str(n) for n in [57,59,60,61]]
cfg.HOSTS=[h for hosts in cfg.GROUPS.values() for h in hosts]
cfg.PORTS={h:2222 if h.endswith('.53') else 22 for h in cfg.HOSTS}
cfg.CONTAINERS={h:('deepep_test' if h in cfg.GROUPS['C32'] else 'openeuler-vllm-ascend-26.3.0.B063' if h in cfg.GROUPS['B32'] else 'deepep_test_zzy') for h in cfg.HOSTS}
retry.prepare.TARGET_HOSTS=cfg.GROUPS['B32']+cfg.GROUPS['C32']

def guard_source():
 probe='''import json,pathlib
root=pathlib.Path(ROOT_VALUE)/'runtime';active=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/name) in args for name in ['worker.py','launch.py','lease.py']):active.append(int(p.name))
 except OSError:pass
print(json.dumps(dict(active_task_processes=active)))
'''.replace('ROOT_VALUE',repr(cfg.ROOT))
 return '''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,subprocess
root=pathlib.Path(MIX_ROOT);receipt=json.loads((root/'two-hour-campaign-once.json').read_text())
assert datetime.now(timezone.utc)<datetime.fromisoformat(receipt['deadline_utc']),'Existing attempt deadline reached'
assert not (root/'benchmark-state.json').exists() and not (root/'mixed-campaign-once.json').exists(),'Inspect previous test before resuming'
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
 except OSError:continue
 assert str(root/'runtime/campaign_server.py') not in args,'Controller still active'
def one(host):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=PROCESS_PROBE,capture_output=True,text=True,timeout=25)
 assert p.returncode==0,p.stderr[-700:]
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
assert all(not n['active_task_processes'] for n in nodes),'Task processes still active'
with (root/'capacity-recovery-once.json').open('x') as stream:json.dump(dict(deadline_utc=receipt['deadline_utc'],selected_hosts=HOSTS_VALUE,cleanup=nodes),stream,indent=2)
print(json.dumps(dict(deadline_utc=receipt['deadline_utc'],nodes=nodes)))
'''.replace('MIX_ROOT',repr(cfg.ROOT)).replace('PROCESS_PROBE',repr(probe)).replace('HOSTS_VALUE',repr(retry.prepare.TARGET_HOSTS))

def main():
 guard=jump(guard_source(),45)
 capacity=json.loads((WORK/'capacity-inventory.json').read_text(encoding='utf-8'))
 chosen={r['host']:r for r in capacity['nodes'] if not r.get('query_failed') and r['host'] in cfg.GROUPS['C32']}
 assert set(chosen)==set(cfg.GROUPS['C32'])
 for row in chosen.values():
  evidence=row['evidence'];assert evidence['host_available_bytes']>350*1024*1024
  candidate=evidence['candidates'][0]
  assert candidate['running'] and candidate['network_mode']=='host' and candidate['host_import_without_npu'] and candidate['cann_exists']
 path=WORK/'environment-inventory.json';inventory=json.loads(path.read_text(encoding='utf-8'))
 inventory['nodes']=[r for r in inventory['nodes'] if r['host'] not in chosen]+list(chosen.values())
 path.write_text(json.dumps(inventory,indent=2),encoding='utf-8')
 with contextlib.redirect_stdout(io.StringIO()):code=retry.prepare.main()
 if code:
  result=dict(stage='offline_preparation_failed',pass_=False,test_started=False,deadline_utc=guard['deadline_utc'],offline=json.loads((WORK/'mixed-offline-state.json').read_text(encoding='utf-8')))
 else:
  import run
  result=jump(run.source(),7400)
  (WORK/'mixed-campaign-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 payload=json.dumps(result);assert len(payload.encode())<60000
 print(payload)
 return 0 if result['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
