import pathlib,json,os,signal,time,datetime,subprocess
BASE=pathlib.Path('/root/deepep-build-validation');roots=[BASE/'ep16-bs32-interleaved-5abd-vs-481d-host79-v1',BASE/'ep16-bs32-three-version-host79-v1'];D=BASE/('ep16-cancel-old-retests-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'));D.mkdir(exist_ok=False)
a={'sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'signals':[],'proof':[],'no_reset_reboot_or_other_jobs':True}
def snapshot():
 out={}
 for f in pathlib.Path('/proc').iterdir():
  if not f.name.isdigit():continue
  try:
   text=(f/'stat').read_text();tail=text[text.rfind(')')+2:].split();out[int(f.name)]={'pid':int(f.name),'ppid':int(tail[1]),'state':tail[0],'start':tail[19],'argv':(f/'cmdline').read_bytes().decode(errors='replace').strip(chr(0)).split(chr(0))}
  except (OSError,ValueError):pass
 return out
def live(item):
 x=snapshot().get(item['pid']);return bool(x and x['start']==item['start'] and x['state']!='Z')
def send(item,sig):
 if live(item):os.kill(item['pid'],sig);a['signals'].append({'pid':item['pid'],'signal':signal.Signals(sig).name})
procs=snapshot();targets=set();controllers=set()
for pid,p in procs.items():
 if pid==os.getpid():continue
 matched=[str(r) for r in roots if any(str(r) in v for v in p['argv'])]
 if not matched:continue
 targets.add(pid);a['proof'].append({'pid':pid,'name':pathlib.Path(p['argv'][0]).name if p['argv'] else '', 'matching_roots':matched})
 parent=p['ppid']
 for _ in range(4):
  q=procs.get(parent)
  if not q or len(q['argv'])!=2 or not pathlib.Path(q['argv'][0]).name.startswith('python') or q['argv'][1]!='-':break
  targets.add(parent);controllers.add(parent);parent=q['ppid']
# A saved control audit may prove a paused controller even after its worker exits.
boot=next(int(x.split()[1]) for x in pathlib.Path('/proc/stat').read_text().splitlines() if x.startswith('btime '));hz=os.sysconf('SC_CLK_TCK')
for root in roots:
 state=root/'comparison-state.json';audit=root/'safe-boundary-control.json'
 if not state.exists() or not audit.exists():continue
 s=json.loads(state.read_text());c=json.loads(audit.read_text());pid=c.get('owned_chain',{}).get('batch_controller_pid');p=procs.get(pid)
 if not p or s.get('status')!='RUNNING':continue
 start=datetime.datetime.fromisoformat(s['started_UTC']).timestamp();actual=boot+int(p['start'])/hz
 if len(p['argv'])==2 and pathlib.Path(p['argv'][0]).name.startswith('python') and p['argv'][1]=='-' and abs(actual-start)<30:
  targets.add(pid);controllers.add(pid);a['proof'].append({'pid':pid,'proof':'saved task controller audit + matching process start within30s of task start'})
# Include descendants only after a root/path or controller identity was proven.
for _ in range(20):
 new={pid for pid,p in procs.items() if p['ppid'] in targets};old=len(targets);targets.update(new)
 if len(targets)==old:break
assert os.getpid() not in targets and 1 not in targets
items=[procs[pid] for pid in targets];a['owned_pid_count']=len(items)
for pid in controllers:send(procs[pid],signal.SIGSTOP)
# TERM all proven task processes; pending TERM is delivered before controllers resume.
for p in items:send(p,signal.SIGTERM)
for pid in controllers:send(procs[pid],signal.SIGCONT)
end=time.monotonic()+20
while time.monotonic()<end and any(live(p) for p in items):time.sleep(.5)
for p in items:
 if live(p):send(p,signal.SIGKILL)
end=time.monotonic()+8
while time.monotonic()<end and any(live(p) for p in items):time.sleep(.5)
a['remaining_owned_pids']=[p['pid'] for p in items if live(p)];a['ledgers']=[]
for root in roots:
 file=root/'comparison-state.json'
 if not file.exists():continue
 s=json.loads(file.read_text());changed=False
 for entry in s.get('runs',[]):
  if entry.get('status')!='RUNNING':continue
  inner=pathlib.Path(entry['root'])/'dispatch-state.json';one=json.loads(inner.read_text()) if inner.exists() else {};row=one.get('runs',[{}])[-1]
  if row.get('status')=='PASS':entry.update(status='PASS',statistics=row.get('statistics'),correctness=row.get('correctness'),exit=row.get('exit'),post_idle=row.get('post_idle'))
  else:
   entry.update(status='CANCELLED',cancelled_by_user=True,performance_eligible=False,correctness='NOT_VERIFIED_CANCELLED');entry.pop('statistics',None)
   if one:
    one['status']='CANCELLED';row.update(status='CANCELLED',cancelled_by_user=True,performance_eligible=False,correctness='NOT_VERIFIED_CANCELLED');row.pop('statistics',None);inner.write_text(json.dumps(one,indent=2))
  changed=True
 if s.get('status')=='RUNNING' or changed:s.update(status='CANCELLED',cancelled_by_user=True,stop_reason='User explicitly requested immediate stop of old retests; interrupted groups excluded from performance');file.write_text(json.dumps(s,indent=2))
 a['ledgers'].append({'root':str(root),'status':s['status'],'passed_groups':sum(x.get('status')=='PASS' for x in s.get('runs',[])),'cancelled_groups':sum(x.get('status')=='CANCELLED' for x in s.get('runs',[]))})
checker=BASE/'ep16-2x8p-5abd8cb157e1-host79-v1/check_npu_status.py';conf=checker.with_name('env_list.json');p=subprocess.run(['/usr/bin/python3',str(checker),str(conf),'--wait-timeout','60','--interval','5'],capture_output=True,text=True,timeout=75);(D/'post-occupancy.json').write_text(p.stdout);occ=json.loads(p.stdout) if p.stdout.strip() else {};a.update(occupancy_exit=p.returncode,safe_to_use_all16=p.returncode==0 and occ.get('safe_to_use') is True,status='CANCELLED_AND_RELEASED' if not a['remaining_owned_pids'] and p.returncode==0 and occ.get('safe_to_use') is True else 'STOP_OR_OCCUPANCY_NOT_CONFIRMED',evidence=str(D));(D/'cancellation.json').write_text(json.dumps(a,indent=2));out={k:v for k,v in a.items() if k not in ['signals','proof']};out['signals']=a['signals'][:15];out['signal_count']=len(a['signals']);text=json.dumps(out,separators=(',',':'));assert len(text.encode())<3600;print(text)
