"""Acquire all eight host locks before launching any worker; retain them through completion."""
NODE_HOLDER = r'''
import contextlib,fcntl,json,os,pathlib,select,signal,sys,time
def command(seconds):
 ready,_,_=select.select([sys.stdin],[],[],seconds)
 return sys.stdin.readline().strip() if ready else 'TIMEOUT'
def expired(signum,frame):raise TimeoutError('LOCK_HOLDER_DEADLINE')
signal.signal(signal.SIGALRM,expired);signal.alarm(540)
lease=open('/tmp/megamoe-eight-npu.lock','a+')
try:
 try:fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:
  print(json.dumps(dict(lock_ready=False,node=CFG['node'],reason='LOCK_BUSY')),flush=True);raise SystemExit(0)
 os.environ['MEGAMOE_LOCK_RUN_ID']=CFG['run_id']
 owner=pathlib.Path('/tmp')/(CFG['run_id']+'-node'+str(CFG['node'])+'-lock-owner.json')
 owner.write_text(json.dumps(dict(pid=os.getpid(),run_id=CFG['run_id'],lock='/tmp/megamoe-eight-npu.lock',acquired_at=time.time())))
 print(json.dumps(dict(lock_ready=True,node=CFG['node'],pid=os.getpid(),inode=os.fstat(lease.fileno()).st_ino)),flush=True)
 if command(35)=='RUN':
  ns=dict(CFG=CFG,SUPERVISOR=SUPERVISOR)
  exec(HOST,ns)
  sys.stdout.flush()
  command(480)
finally:
 lease.close()
'''

JUMP_LAUNCH = r'''
import select
holders={}
def receive(proc,seconds):
 ready,_,_=select.select([proc.stdout],[],[],seconds)
 if not ready:raise TimeoutError('LOCK_PROTOCOL_TIMEOUT')
 line=proc.stdout.readline()
 if not line:raise RuntimeError('LOCK_PROTOCOL_CLOSED')
 return json.loads(line)
try:
 def acquire(node):
  root='/dev/shm/combine-slice-e5b6781b-node'+str(node)
  cfg=dict(node=node,root=root,source=root+'/'+JOB['kind']+'-'+JOB['revision'][:7]+'/src',data='/dev/shm/'+RUN_ID+'-node'+str(node),label=label,revision=JOB['revision'],run_id=RUN_ID,kind=JOB['kind'],bs=JOB['bs'],variants=JOB['variants'],experiment_env={},port=PORT_BASE+ATTEMPT,timeout=400,capture_timer1=False)
  script='CFG='+repr(cfg)+'\nSUPERVISOR='+repr(SUPERVISOR)+'\nHOST='+repr(HOST)+'\n'+LOCK_HOLDER
  proc=subprocess.Popen(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+HOSTS[node],shlex.join(['python3','-u','-c',script])],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,bufsize=1)
  holders[node]=proc
  return receive(proc,15)
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
  futures={pool.submit(acquire,n):n for n in range(8)}
  for future in concurrent.futures.as_completed(futures):
   node=futures[future]
   try:lock_rows.append(future.result())
   except Exception as error:lock_rows.append(dict(node=node,lock_ready=False,reason=type(error).__name__))
 if len(lock_rows)!=8 or not all(n['lock_ready'] for n in lock_rows):
  lock_state='LOCK_NOT_ACQUIRED'
 elif not occupancy().get('safe_to_use'):
  lock_state='FRESH_GATE_NOT_IDLE'
 else:
  lock_state='LAUNCHED'
  report['started_npu']=True;report['lock_acquisition']=sorted(lock_rows,key=lambda n:n['node']);save('NPU_RUNNING_'+JOB['id'])
  for proc in holders.values():proc.stdin.write('RUN\n');proc.stdin.flush()
  def finish(node):
   try:return receive(holders[node],460)
   except Exception as error:return dict(node=node,error_type=type(error).__name__,owned_remaining=None)
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:states=list(pool.map(finish,range(8)))
finally:
 for proc in holders.values():
  try:proc.stdin.write('RELEASE\n');proc.stdin.flush();proc.stdin.close()
  except (BrokenPipeError,OSError,ValueError):pass
 for proc in holders.values():
  try:proc.wait(timeout=12)
  except subprocess.TimeoutExpired:proc.terminate();proc.wait(timeout=8)
'''


def runtime(source):
    begin=source.index('    def launch(node):')
    end=source.index("    report['workers']=[dict(label=label,nodes=states)]",begin)
    source=source[:begin]+"    lock_rows=[];states=[];lock_state=None\n"+'\n'.join('    '+line if line else '' for line in JUMP_LAUNCH.splitlines())+'\n'+source[end:]
    source=source.replace("report.update(started_npu=True,job=JOB,execution_mode='one_bs_one_moe_root')","report.update(started_npu=False,job=JOB,execution_mode='one_bs_one_moe_root',resource_lock='/tmp/megamoe-eight-npu.lock')")
    source=source.replace("    save('NPU_RUNNING_'+JOB['id'])","    save('ACQUIRING_LOCKS')",1)
    source=source.replace("    if not all(n.get('owned_remaining')==0 for n in states):","    if lock_state!='LAUNCHED':\n        report['lock_acquisition']=lock_rows;save(lock_state)\n    elif not all(n.get('owned_remaining')==0 for n in states):")
    compile(source,'locked-single-bs-runtime','exec')
    return source
