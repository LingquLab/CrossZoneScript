
import contextlib,fcntl,json,os,pathlib,select,signal,sys,time
def command(seconds):
 ready,_,_=select.select([sys.stdin],[],[],seconds)
 return sys.stdin.readline().strip() if ready else 'TIMEOUT'
def expired(signum,frame):raise TimeoutError('LOCK_HOLDER_DEADLINE')
signal.signal(signal.SIGALRM,expired);signal.alarm(570)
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
