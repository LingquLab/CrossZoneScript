"""Recover completed BS256 from immutable records; never launch an NPU worker."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib,json,pathlib,subprocess
import controller
ROOT=pathlib.Path(__file__).parent
RUN='20261213T080640Z-m128-bs256-baseline'


def main():
 result=dict(stage='bs256_recovery_failed',pass_=False,read_only_npu=True,test_relaunched=False)
 try:
  previous=ROOT/'benchmark-state.json';original=ROOT/'recovery-original-benchmark-state.json'
  if not original.exists():
   state=json.loads(previous.read_text())
   assert state['active_run']==RUN and state['error_type']=='KeyError' and state['error']=="'alignment_rejections'" and not state['cases']
   original.write_bytes(previous.read_bytes())
  state=json.loads(original.read_text())
  assert state['active_run']==RUN and state['commits']=={'m128':'409f609c672d16b368ea97001daa91b7e8c94012'}
  records=ROOT/(RUN+'-records.json');saved=json.loads(records.read_text())
  def one(item):
   node,host=item
   source='''import json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);folder=root/'results'/RUN_VALUE
monitor=json.loads((folder/('host-node'+str(NODE_VALUE)+'-ownership-monitor.json')).read_text())
assert monitor and all(not r['unknown_pids'] and r['counts']['indeterminate']==0 for r in monitor)
probe="import json,pathlib; p=pathlib.Path("+repr(str(folder/('node'+str(NODE_VALUE)+'-exit.json')))+"); print(p.read_text())"
p=subprocess.run(['docker','exec','deepep_test','python3','-c',probe],capture_output=True,text=True,timeout=15)
assert p.returncode==0 and json.loads(p.stdout)['exit_code']==0
print(json.dumps(dict(host=HOST_VALUE,node=NODE_VALUE,exit_code=0,ownership_clean=True,monitor_samples=len(monitor))))
'''.replace('ROOT_VALUE',repr(str(ROOT))).replace('RUN_VALUE',repr(RUN)).replace('NODE_VALUE',str(node)).replace('HOST_VALUE',repr(host))
   audit=controller.ssh(host,source,30);fresh=controller.collect(host,node,RUN)
   assert not fresh.get('abort_request') and not fresh['errors']
   assert fresh['rows']==saved[node]['rows'],'Saved/container rank records differ'
   return audit,fresh
  with ThreadPoolExecutor(max_workers=8) as pool:checked=list(pool.map(one,enumerate(controller.HOSTS)))
  rows=[row for audit,node in checked for row in node['rows']]
  case=controller.summarize(rows,'m128',256,'baseline')
  case.update(run_id=RUN,recovered_from_saved_records=True,source_record_sha256=hashlib.sha256(records.read_bytes()).hexdigest(),original_collection_error="KeyError: 'alignment_rejections'",node_logs=[node['log'] for audit,node in checked])
  (ROOT/'bs256-recovered.json').write_text(json.dumps(case,indent=2))
  exported=dict(case);exported.pop('round_max_us')
  result.update(stage='bs256_recovered_from_saved_records',pass_=True,case=exported,nodes=[audit for audit,node in checked],npu_worker_launched=False)
 except Exception as exc:result.update(error_type=type(exc).__name__,error=str(exc)[-1600:])
 result['observed_at_utc']=datetime.now(timezone.utc).isoformat()
 (ROOT/'recovery-state.json').write_text(json.dumps(result,indent=2));print(json.dumps(result));return 0 if result['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
