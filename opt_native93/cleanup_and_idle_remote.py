"""Read-only old-session liveness and optional occupancy. No signals or device init."""
import pathlib,json,hashlib,os,importlib.util,sys
r=pathlib.Path(OLD_ROOT);ledger=json.loads((r/'launch-once.json').read_text());gr=pathlib.Path(ledger['guard_root']);assert gr.resolve().is_relative_to(r.resolve())
identity=json.loads((gr/'owned-session.json').read_text());nonce=ledger['nonce'];captured={}
for line in (gr/'guard-events.jsonl').read_text().splitlines():
 row=json.loads(line)
 if row.get('event')=='owned_process':captured[row['identity']['pid']]=row['identity']['start_ticks']
live=[];unknown=[];reused=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit() or int(p.name)==os.getpid():continue
 try:
  fields=(p/'stat').read_text().rsplit(')',1)[1].split();pid=int(p.name);state=fields[0];sid=int(fields[3]);ticks=int(fields[19])
  if state=='Z':continue
  same_session=sid==identity['sid'] and ticks>=identity['start_ticks']
  same_captured=captured.get(pid)==ticks
  try:tagged=('DEEPEP_CANN93_EXPERIMENT='+nonce).encode() in (p/'environ').read_bytes().split(b'\0')
  except FileNotFoundError:continue
  except OSError as exc:
   unknown.append({'pid':pid,'start_ticks':ticks,'same_session':same_session,'same_captured':same_captured,'error':type(exc).__name__});continue
  if tagged or same_session or same_captured:live.append({'pid':pid,'start_ticks':ticks,'state':state,'sid':sid,'nonce_matches':tagged,'same_session':same_session,'same_captured':same_captured})
  elif pid in captured:reused.append({'pid':pid,'old_start_ticks':captured[pid],'current_start_ticks':ticks})
 except FileNotFoundError:continue
 except (OSError,ValueError,IndexError) as exc:unknown.append({'pid':int(p.name),'error':type(exc).__name__})
actual=json.loads((gr/'guard-result.json').read_text())
out={'old_root':str(r),'guard_root':str(gr),'old_guard_cleanup_confirmed':actual.get('cleanup_confirmed'),'old_nonce_sha256':hashlib.sha256(nonce.encode()).hexdigest(),'cleanup_confirmed_now':not live and not unknown,'live_owned_or_session_members':live,'unverifiable_processes':unknown[:8],'unverifiable_count':len(unknown),'reused_historical_PIDs_not_owned':reused[:8],'signals_sent':False}
if PROBE_IDLE and out['cleanup_confirmed_now']:
 p=r/'private-guard/guard.py';assert hashlib.sha256(p.read_bytes()).hexdigest()=='8173cfeaa5edc2e141c97f9b8eb48a439b9e71bd143c401eaef5487e00bb0481'
 spec=importlib.util.spec_from_file_location('readonly_candidate_probe',str(p));g=importlib.util.module_from_spec(spec);sys.modules[spec.name]=g;spec.loader.exec_module(g)
 value=g.snapshot(owner=None,budget=8)
 cards=value.get('cards',[]);out['occupancy']={'available':value.get('available') is True and len(cards)==16,'reason':value.get('reason'),'verified_cards':sum(c.get('verified') is True for c in cards),'occupied_cards':[c['card'] for c in cards if c.get('foreign_pids') or c.get('identity_unverifiable_pids')],'occupied_pid_count':len({pid for c in cards for pid in c.get('foreign_pids',[])}),'unknown_pid_count':len({pid for c in cards for pid in c.get('identity_unverifiable_pids',[])}),'foreign':[{'card':c['card'],'pids':c.get('foreign_pids',[])} for c in cards if c.get('foreign_pids')]}
print(json.dumps(out))
