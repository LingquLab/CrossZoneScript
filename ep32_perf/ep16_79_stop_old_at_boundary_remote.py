import pathlib,json,os,signal,time,datetime
R=pathlib.Path('/root/deepep-build-validation/ep16-bs32-interleaved-5abd-vs-481d-host79-v1');state=R/'comparison-state.json';audit=R/'safe-boundary-control.json';assert not audit.exists(),'Read existing control receipt; do not replay signals'
a={'started_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'signals':[],'no_signal_to_device_workers':True};master=None;frozen=False;terminated=False

def save():audit.write_text(json.dumps(a,indent=2))
def proc(pid):
 p=pathlib.Path('/proc')/str(pid);stat=(p/'stat').read_text();tail=stat[stat.rfind(')')+2:].split();return {'pid':pid,'ppid':int(tail[1]),'state':tail[0],'start':tail[19],'argv':(p/'cmdline').read_bytes().decode(errors='replace').strip(chr(0)).split(chr(0))}
def same(pid,expected):
 try:return proc(pid)['start']==expected
 except OSError:return False
def send(pid,start,sig):
 assert same(pid,start),'PID identity changed';os.kill(pid,sig);a['signals'].append({'pid':pid,'signal':signal.Signals(sig).name});save()
try:
 s=json.loads(state.read_text());a['initial_status']=s['status']
 if s['status'] in ['PASS','STOPPED_AT_BOUNDARY']:a['status']='ALREADY_FINISHED_NO_SIGNAL'
 elif s['status']!='RUNNING':a['status']='STOPPED_REQUIRES_DIAGNOSIS_NO_SIGNAL'
 else:
  last=s['runs'][-1];target=last['root'];found=[]
  for p in pathlib.Path('/proc').iterdir():
   if not p.name.isdigit():continue
   try:
    item=proc(int(p.name))
    if item['argv'] and pathlib.Path(item['argv'][0]).name=='timeout' and any(target in v for v in item['argv']):found.append(item)
   except (OSError,ValueError):pass
  if not found:
   latest=json.loads(state.read_text());a.update(status='NO_ACTIVE_CASE_MATCH_NO_SIGNAL',observed_status=latest['status'])
  else:
   assert len(found)==1,'Ambiguous device launcher';worker=found[0];inner=proc(worker['ppid']);master=proc(inner['ppid'])
   for item in [inner,master]:assert len(item['argv'])==2 and pathlib.Path(item['argv'][0]).name.startswith('python') and item['argv'][1]=='-' and item['pid']>1,'Unproven controller ancestry'
   assert master['pid']!=os.getpid();assert json.loads(state.read_text())['runs'][-1]['root']==target,'Case boundary advanced before pause; no signal'
   a['owned_chain']={'device_launcher_pid':worker['pid'],'case_controller_pid':inner['pid'],'batch_controller_pid':master['pid'],'case_root':target};save();send(master['pid'],master['start'],signal.SIGSTOP);frozen=True
   deadline=time.monotonic()+1600;done=None
   while time.monotonic()<deadline:
    p=pathlib.Path(target)/'dispatch-state.json'
    if p.exists():
     one=json.loads(p.read_text());row=one.get('runs',[{}])[-1]
     if row.get('status') in ['PASS','EXITED'] and row.get('exit') is not None and row.get('post_idle'):
      try:child=proc(inner['pid']);exited=child['state']=='Z'
      except OSError:exited=True
      if exited:done=row;break
    time.sleep(1)
   assert done is not None,'Current case not safely terminal within bound; resume old controller'
   send(master['pid'],master['start'],signal.SIGTERM);send(master['pid'],master['start'],signal.SIGCONT);frozen=False
   for _ in range(50):
    if not same(master['pid'],master['start']) or proc(master['pid'])['state']=='Z':terminated=True;break
    time.sleep(.1)
   assert terminated,'Controller stop not confirmed'
   current=json.loads(state.read_text());entry=current['runs'][-1];assert entry['root']==target;entry.update(status=done['status'],exit=done['exit'],correctness=done.get('correctness'),statistics=done.get('statistics'),clock=done.get('clock_acceptance'),tail_samples=done.get('tail_samples'),post_idle=True,error=done.get('error'))
   passed=done['status']=='PASS' and all(x['status']=='PASS' for x in current['runs']);current.update(status='STOPPED_AT_BOUNDARY' if passed else 'STOPPED',stop_reason='User changed from two versions to balanced three-version rounds; current device group finished normally');state.write_text(json.dumps(current,indent=2));a.update(status='STOPPED_AT_SAFE_GROUP_BOUNDARY',comparison_status=current['status'],last_case={'root':target,'status':done['status'],'exit':done['exit'],'post_idle':True},completed_cases=sum(x['status']=='PASS' for x in current['runs']))
except Exception as e:a.update(status='CONTROL_NOT_COMPLETED',error=type(e).__name__+': '+str(e)[:300])
finally:
 if frozen and master and same(master['pid'],master['start']):
  send(master['pid'],master['start'],signal.SIGCONT);a['old_controller_resumed']=True
 save()
a['evidence']=str(audit);text=json.dumps(a,separators=(',',':'));assert len(text.encode())<3300;print(text)
