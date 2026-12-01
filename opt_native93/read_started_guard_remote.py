"""Read the ledger-selected guard, never the last globbed attempt. No signals/API calls."""
import pathlib,json,hashlib,os
r=pathlib.Path(ROOT);ledger=json.loads((r/'launch-once.json').read_text());gr=pathlib.Path(ledger['guard_root'])
assert gr.resolve().is_relative_to(r.resolve()) and gr.name.startswith('guard-evidence-')
assert (gr/'guard-events.jsonl').stat().st_size<=64*1024*1024
owned_root=json.loads((gr/'owned-session.json').read_text())
events=[];owned={};started=[];negative=[];timeline=[]
with (gr/'guard-events.jsonl').open() as stream:
 for index,line in enumerate(stream,1):
  row=json.loads(line);kind=row.get('event');events.append(row)
  if kind=='owned_process':owned.setdefault(row['identity']['pid'],[]).append({'event_line':index,'utc':row.get('utc'),'monotonic':row.get('monotonic'),'identity':row['identity']})
  if kind=='started':started.append({'line':index,'utc':row.get('utc'),'monotonic':row.get('monotonic'),'root_identity':row.get('root_identity')})
  if kind in ('ready','armed','started','abort_requested','cleanup_complete','finished'):timeline.append({'line':index,**row})
  if kind=='snapshot' and (row.get('result') or {}).get('available') is False:
   result=row['result'];cards=[]
   for card in result.get('cards',[]):
    if card.get('foreign_pids') or card.get('identity_unverifiable_pids') or not card.get('verified'):
     cards.append({k:card.get(k) for k in ('card','verified','own_pids','foreign_pids','identity_unverifiable_pids','identity_observations','memory_samples')})
   negative.append({'line':index,'utc':row.get('utc'),'monotonic':row.get('monotonic'),'reason':result.get('reason'),'cards':cards})
assert len(started)==1 and started[0]['root_identity']==owned_root,'Ledger/start/owned root mismatch'
first_after=next((row for row in negative if row['line']>started[0]['line']),None)
sampler_file=r/'sampler-summary.json';sampler=json.loads(sampler_file.read_text()) if sampler_file.is_file() else {}
correlations=[]
if first_after:
 for card in first_after['cards']:
  for obs in card.get('identity_observations') or []:
   pid=obs['pid'];captures=owned.get(pid,[]);samples=[w for w in sampler.get('workers',[]) if w['pid']==pid]
   prior=[x for x in captures if x.get('monotonic',float('inf'))<=obs.get('started_monotonic',-1)]
   current={'pid':pid,'exists_now':False}
   try:
    fields=pathlib.Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split();current.update(exists_now=True,state=fields[0],start_ticks=int(fields[19]),sid=int(fields[3]))
    try:current['nonce_matches_now']=('DEEPEP_CANN93_EXPERIMENT='+ledger['nonce']).encode() in pathlib.Path('/proc',str(pid),'environ').read_bytes().split(b'\0')
    except OSError as exc:current['nonce_read_error']=type(exc).__name__
   except FileNotFoundError:pass
   except (OSError,ValueError) as exc:current['identity_read_error']=type(exc).__name__
   correlations.append({'card':card['card'],'observation':obs,'captures_before_observation':prior[-2:],'sampler':samples,'now':current})
guard_result=json.loads((gr/'guard-result.json').read_text()) if (gr/'guard-result.json').is_file() else None
candidate=r/'private-guard/guard.py';entry=r/'guard_entry.py'
print(json.dumps({'root':str(r),'ledger':ledger,'guard_root':str(gr),'attempt':gr.name.removeprefix('guard-evidence-'),'owned_root':owned_root,'started':started,'actual_guard_result':guard_result,'guard_sha256':hashlib.sha256(candidate.read_bytes()).hexdigest(),'guard_entry_sha256':hashlib.sha256(entry.read_bytes()).hexdigest(),'timeline':timeline,'first_negative_after_started':first_after,'earlier_negative_count':sum(x['line']<started[0]['line'] for x in negative),'correlations':correlations,'worker_count':sampler.get('worker_count'),'new_device_launch':False,'signals_sent':False}))
