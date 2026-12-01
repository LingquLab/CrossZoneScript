"""Bounded read-only runtime rejection audit. Does not create/retry a launch."""
import pathlib,json,runpy,hashlib,uuid,concurrent.futures

def main():
 assets=pathlib.Path(__file__).resolve().parent
 manifest=json.loads((assets/'files.sha256.json').read_text())
 for name in ('read2609.py','read_started_guard_remote.py'):assert hashlib.sha256((assets/name).read_bytes()).hexdigest()==manifest[name]
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');series=state/'cann93-deepep-f958288f'
 case=series/'native-opt93-2609-correctness-b98a0237c036';root='/root/deepep-test-validation/'+case.name
 audit=case/('readonly-started-guard-audit-'+uuid.uuid4().hex[:10]);audit.mkdir()
 m=runpy.run_path(str(state/'productfa10-performance-driver.py'))
 def read(host):
  try:return {'host':host,'evidence':m['remote'](host,'ROOT='+repr(root)+'\n'+(assets/'read_started_guard_remote.py').read_text(),90)}
  except Exception as exc:return {'host':host,'error':type(exc).__name__+': '+str(exc)[-700:]}
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,['90.90.93.83','90.90.93.86']))
 (audit/'full-remote-evidence.json').write_text(json.dumps(rows,indent=2))
 for row in rows:
  v=row.get('evidence')
  if not v:continue
  attempt=v['attempt'];assert attempt.isalnum() and len(attempt)<=16
  path=case/'execution'/attempt/'coordinator.jsonl';assert path.stat().st_size<=64*1024*1024
  records=[json.loads(line) for line in path.read_text().splitlines()]
  selected=[];host_starts={};first_negative=v['first_negative_after_started'];target=first_negative.get('monotonic') if first_negative else None
  for index,event in enumerate(records,1):
   payload=event.get('payload') or {};host=event.get('host')
   if event.get('event')=='peer_event' and payload.get('event')=='started':host_starts.setdefault(host,index)
   if (event.get('event')=='peer_event' and host==row['host'] and payload.get('event')=='snapshot' and payload.get('monotonic')==target):
    selected.append({'co_line':index,'received_utc':event.get('utc'),'received_monotonic':event.get('monotonic'),'guard_monotonic':target,'same_host_started_already':host in host_starts,'started_hosts_so_far':dict(host_starts),'payload':payload})
   if event.get('event')=='stop_all_owned_only' and len(selected)<10:selected.append({'co_line':index,**event})
  v['co_receipt_evidence']=selected;v['co_host_started_line']=host_starts.get(row['host']);v['co_journal']=str(path)
 (audit/'full-correlated-evidence.json').write_text(json.dumps(rows,indent=2))
 summary={'archive':str(audit),'new_device_launch':False,'signals_sent':False,'hosts':[]}
 for row in rows:
  v=row.get('evidence',{});negative=v.get('first_negative_after_started') or {};correlations=[]
  for c in v.get('correlations',[])[:4]:
   o=c['observation'];correlations.append({'card':c['card'],'observation':{k:o.get(k) for k in ('pid','classification','reason','started_utc','started_monotonic','identity','nonce_matches','nonce_matches_after_capture','cached_start_ticks','capture_accepted','identity_after_capture')},'prior_owned':c['captures_before_observation'],'sampler':c['sampler'],'now':c['now']})
  receipts=[x for x in v.get('co_receipt_evidence',[]) if 'guard_monotonic' in x]
  summary['hosts'].append({'host':row['host'],'error':row.get('error'),'guard_root':v.get('guard_root'),'started':v.get('started'),'actual_guard_result':v.get('actual_guard_result'),'first_rejected_snapshot':{k:negative.get(k) for k in ('line','utc','monotonic','reason')},'correlation_count':len(v.get('correlations',[])),'correlations':correlations,'co_exact_snapshot_receipts':receipts,'guard_sha256':v.get('guard_sha256'),'earlier_negative_count':v.get('earlier_negative_count')})
 # Keep direct output bounded; all details are retained under the audit directory.
 (audit/'summary.json').write_text(json.dumps(summary,indent=2));text=json.dumps(summary)
 if len(text.encode())>10000:
  for h in summary['hosts']:h['correlations']=h['correlations'][:1]
 print(json.dumps(summary))
 if any('error' in x for x in rows):raise SystemExit(1)
if __name__=='__main__':main()
