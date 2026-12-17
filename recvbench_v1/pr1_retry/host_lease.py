"""Host-level flock lease held before launch and until the controller releases all nodes."""
import fcntl,json,os,subprocess,sys
LOCK='/tmp/megamoe-eight-npu.lock'
stream=open(LOCK,'a+b')
try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:
 print(json.dumps(dict(kind='busy',lock=LOCK)),flush=True);sys.exit(0)
stat=os.fstat(stream.fileno())
print(json.dumps(dict(kind='locked',lock=LOCK,pid=os.getpid(),device=stat.st_dev,inode=stat.st_ino)),flush=True)
line=sys.stdin.buffer.readline()
if line:
 message=json.loads(line)
 if message['action']=='run':
  command=message['command']
  assert command[:5]==['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3']
  assert command[5:7]==['/opt/pr3/venv/bin/python3','/tmp/pr3-recvbench-20261217-pr1-r3/recvbench-pr1p-node.py']
  try:
   p=subprocess.run(command,capture_output=True,timeout=1920)
   rows=[]
   for value in p.stdout.decode(errors='replace').splitlines():
    try:rows.append(json.loads(value))
    except ValueError:pass
   result=dict(kind='complete',exit=p.returncode,result=rows[-1] if rows else None,
       error_tail=[s[:800] for s in p.stderr.decode(errors='replace').splitlines() if s.strip()][-4:])
  except subprocess.TimeoutExpired:result=dict(kind='complete',exit=124,result=None,error_tail=['Bounded node command exceeded 1920 seconds; inspect owned workers before any recovery'])
  print(json.dumps(result),flush=True)
  # Even a faster node holds its eight-device lock until every node has finished.
  line=sys.stdin.buffer.readline()
  if line:assert json.loads(line)['action']=='release'
 else:assert message['action']=='release'
fcntl.flock(stream,fcntl.LOCK_UN)
stream.close()
print(json.dumps(dict(kind='released',lock=LOCK,pid=os.getpid())),flush=True)
