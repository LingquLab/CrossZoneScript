import pathlib,os,json,subprocess,signal,time,datetime,concurrent.futures,hashlib
started=time.monotonic();stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ');root=pathlib.Path('/root/deepep-build-validation/authorized-host79-occupant-cleanup-'+stamp);root.mkdir(exist_ok=False)
assert hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'),'PID identity-safe signaling unavailable; stop'
def save(name,value):(root/(name+'.json')).write_text(json.dumps(value,indent=2))
def identity(pid):
 try:
  p=pathlib.Path('/proc')/str(pid);raw=(p/'stat').read_text();fields=raw[raw.rfind(')')+2:].split();argv=[x.decode(errors='replace') for x in (p/'cmdline').read_bytes().split(bytes([0])) if x]
  return {'pid':pid,'starttime':fields[19],'ppid':int(fields[1]),'state':fields[0],'exe':os.readlink(p/'exe'),'argv':argv}
 except (OSError,ValueError,IndexError):return None
def safe(x):
 if not x:return None
 out={k:v for k,v in x.items() if k!='argv'};args=[];hide=False
 for a in x['argv'][:24]:
  if hide:args.append('[redacted]');hide=False;continue
  low=a.lower()
  if any(s in low for s in ['password','token','secret','credential','access_key']):
   args.append(a.split('=')[0]+'=[redacted]' if '=' in a else a);hide='=' not in a
  elif len(a)>200:args.append('[long-argument sha256:'+hashlib.sha256(a.encode()).hexdigest()[:16]+']')
  else:args.append(a)
 out['cmdline']=args;return out
protected={1,os.getpid()};cur=identity(os.getpid())
while cur and cur['ppid']>1 and cur['ppid'] not in protected:
 protected.add(cur['ppid']);cur=identity(cur['ppid'])
def snapshot(label):
 def probe(device):
  try:
   p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=7,env=dict(os.environ,LC_ALL='C'))
   (root/(label+'-device-'+str(device)+'.log')).write_text(p.stdout+p.stderr);pids=[];recognized=False
   for line in p.stdout.splitlines():
    left,sep,right=line.partition(':')
    if not sep:continue
    if left.strip()=='Process id' and right.strip().split() and right.strip().split()[0].isdigit():pids.append(int(right.strip().split()[0]))
    if left.strip()=='NPU ID' and right.strip().split() and right.strip().split()[0]==str(device):recognized=True
   return {'device':device,'exit':p.returncode,'pids':list(dict.fromkeys(pids)),'state':'busy' if p.returncode==0 and pids else 'idle' if p.returncode==0 and recognized else 'indeterminate'}
  except subprocess.TimeoutExpired:return {'device':device,'state':'indeterminate','pids':[],'error':'probe_timeout'}
 with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:devices=list(pool.map(probe,range(16)))
 result={'UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'devices':devices,'idle':all(x['state']=='idle' for x in devices),'indeterminate':any(x['state']=='indeterminate' for x in devices)};save(label,result);return result
before=snapshot('before');mapping={}
for d in before['devices']:
 for pid in d['pids']:mapping.setdefault(pid,[]).append(d['device'])
records={pid:identity(pid) for pid in mapping};ancestors={}
for pid,x in records.items():
 chain=[];cur=x
 for _ in range(6):
  if not cur or cur['ppid']<=1:break
  cur=identity(cur['ppid'])
  if not cur:break
  chain.append(safe(cur));ancestors[cur['pid']]=cur
 if x:x['devices']=mapping[pid];x['parent_chain']=chain
save('process-identities',{str(pid):safe(x) for pid,x in records.items()})
actions=[];skipped=[];targets={};launchers={}
def compute(x):
 if not x or x['pid'] in protected:return False
 exe=pathlib.Path(x['exe']).name.lower()
 if any(t in exe for t in ['sshd','systemd','driver','daemon','npu-smi','ascend-monitor']):return False
 if x['exe']=='/usr/local/Ascend/cann-9.2.T101/tools/hccl_test/bin/reduce_test':return True
 return exe.startswith(('python','torchrun','pytest','benchmark','test_')) or any(pathlib.Path(a).name.startswith(('test_','benchmark')) and a.endswith('.py') for a in x['argv'][1:3])
for pid,x in records.items():
 if compute(x):targets[pid]=x
 else:skipped.append({'pid':pid,'devices':mapping[pid],'reason':'not verified computational process or identity unavailable'})
# A launcher is included only when it is an actual ancestor of a verified occupant and has an explicit torch distributed elastic launcher command.
for pid,x in ancestors.items():
 if pid in protected or pid in targets or not compute(x):continue
 args=x['argv'];explicit=any(pathlib.Path(a).name=='torchrun' or a=='torch.distributed.run' for a in args)
 if explicit:launchers[pid]=x
save('verified-targets',{'occupants':{str(k):safe(v) for k,v in targets.items()},'launchers':{str(k):safe(v) for k,v in launchers.items()},'skipped':skipped})
def send(x,sig,reason):
 pid=x['pid'];current=identity(pid)
 if not current or current['starttime']!=x['starttime']:
  actions.append({'pid':pid,'action':'natural_exit_or_identity_changed','reason':reason});save('actions',actions);return
 fd=None
 try:
  fd=os.pidfd_open(pid,0);again=identity(pid)
  if not again or again['starttime']!=x['starttime'] or again['exe']!=x['exe']:
   actions.append({'pid':pid,'action':'skipped_identity_changed'});return
  signal.pidfd_send_signal(fd,sig,None,0);actions.append({'pid':pid,'starttime':x['starttime'],'action':signal.Signals(sig).name,'reason':reason})
 except ProcessLookupError:actions.append({'pid':pid,'action':'natural_exit'})
 except OSError as e:actions.append({'pid':pid,'action':'signal_failed','error':type(e).__name__})
 finally:
  if fd is not None:os.close(fd)
  save('actions',actions)
if before['indeterminate']:
 skipped.append({'reason':'initial16-device snapshot indeterminate; no signals sent'})
else:
 for x in launchers.values():send(x,signal.SIGTERM,'verified same-job elastic ancestor; avoid worker respawn')
 for x in targets.values():send(x,signal.SIGTERM,'fresh proc-mem verified computational occupant')
 if targets or launchers:
  time.sleep(10)
  term_after=snapshot('after-term');still_occupying={pid for d in term_after['devices'] for pid in d['pids']}
  for pid,x in targets.items():
   now=identity(pid)
   if now and now['starttime']==x['starttime'] and pid in still_occupying:send(x,signal.SIGKILL,'same identity still occupying device after TERM10s')
   elif not now or now['starttime']!=x['starttime']:actions.append({'pid':pid,'action':'exited_after_TERM'})
  save('actions',actions)
after=snapshot('after');remaining=[]
for pid,x in {**launchers,**targets}.items():
 now=identity(pid)
 remaining.append({'pid':pid,'same_identity_alive':bool(now and now['starttime']==x['starttime']),'state':now['state'] if now and now['starttime']==x['starttime'] else None})
residual={pid:identity(pid) for d in after['devices'] for pid in d['pids']};save('residual-identities',{str(k):safe(v) for k,v in residual.items()});save('exact-residual-check',remaining)
o={'status':'IDLE' if after['idle'] else 'STOPPED_NOT_IDLE','host':'90.90.93.79','evidence_root':str(root),'before':before,'occupants':{str(k):safe(v) for k,v in records.items()},'verified_launchers':{str(k):safe(v) for k,v in launchers.items()},'actions':actions,'skipped':skipped,'after':after,'exact_residual_check':remaining,'remaining_occupant_pids':list(residual),'elapsed_seconds':time.monotonic()-started,'no_reset_no_other_hosts_no_build_no_test':True};save('receipt',o)
cleanup_result=o
CLEANUP_EVIDENCE_ROOT=str(root)
if not after['idle'] or before['indeterminate']:
 print(json.dumps(cleanup_result,separators=(',',':')))
 raise SystemExit('Cleanup did not establish16idle; no baseline launch')
