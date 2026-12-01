import pathlib,json,os
r=pathlib.Path(ROOT)
assert r.is_dir() and (r/'launcher-cpu-identity.json').is_file()
assert not (r/'launch-once.json').exists(),'Launch ledger exists'
assert not (r/'correctness-result.json').exists(),'Correctness report exists'
assert (r/'jit-cache').is_dir() and not any((r/'jit-cache').iterdir()),'Cache was used'
assert not list(r.rglob('owned-session.json')),'Popen ownership record exists'
guards=[];foreign=[];started=[];snapshots=0
for f in sorted(r.rglob('guard-result.json')):
 assert f.stat().st_size<1024*1024
 v=json.loads(f.read_text());guards.append(dict(file=str(f),**v))
 assert v.get('launcher_started') is False or (v.get('status')=='NOT_LAUNCHED_UNAVAILABLE' and v.get('device_launch') is False),str(f)
for f in sorted(r.rglob('guard-events.jsonl')):
 assert f.stat().st_size<64*1024*1024,'Log exceeds bounded audit budget'
 for line in f.read_text().splitlines():
  v=json.loads(line)
  if v.get('event')=='started':started.append({'file':str(f),'event':v})
  if v.get('event')=='snapshot':
   snapshots+=1
   for card in (v.get('result') or {}).get('cards',[]):
    if card.get('foreign_pids') or card.get('identity_unverifiable_pids'):
     foreign.append({'file':str(f),'utc':v.get('utc'),'monotonic':v.get('monotonic'),'card':card.get('card'),'verified':card.get('verified'),'foreign_pids':card.get('foreign_pids'),'unknown_pids':card.get('identity_unverifiable_pids'),'identity_observations':card.get('identity_observations'),'query_timing':{k:{n:q.get(n) for n in ('ok','started_monotonic','finished_monotonic','started_utc','finished_utc')} for k,q in card.get('queries',{}).items()}})
assert guards and not started,'No completed guard proof, or started event exists'
worker_records=[]
for f in r.glob('sampler*-summary.json'):
 v=json.loads(f.read_text());worker_records.append({'file':str(f),'worker_count':v.get('worker_count')})
 assert v.get('worker_count')==0,'Worker evidence exists'
assert worker_records,'Missing sampler proof'
cache=('EP_JIT_CACHE_DIR='+str(r/'jit-cache')).encode();live=[]
for q in pathlib.Path('/proc').iterdir():
 if not q.name.isdigit() or int(q.name)==os.getpid():continue
 try:
  env=(q/'environ').read_bytes().split(b'\0');cmd=(q/'cmdline').read_bytes()
  if cache in env or str(r/'guard_entry.py').encode() in cmd:live.append(int(q.name))
 except FileNotFoundError:pass
 except PermissionError:raise AssertionError('Process visibility unknown')
assert not live,live
out={'foreign_observation_count':len(foreign),'worker_counts':[v['worker_count'] for v in [json.loads(p.read_text()) for p in r.glob('sampler*-summary.json')]],'no_launch_proved':True,'root':str(r),'guards':guards,'started_events':started,'snapshots':snapshots,'foreign_identity_observations':foreign[:16],'worker_records':worker_records,'ledger_exists':False,'cache_empty':True,'live_after':live,'signals_sent':False}
(r/'no-launch-proof.json').write_text(json.dumps(out,indent=2));print(json.dumps(out))
