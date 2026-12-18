
import concurrent.futures,json,os,pathlib,re,subprocess,time
def external():
 def check(i):
  try:
   p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=8)
   if p.returncode:return 'unknown'
   ids=re.findall(r'(?im)Process id\s*:\s*(\d+)',p.stdout)
   if not ids:
    return 'idle' if ('No process in device.' in p.stdout or re.search(r'NPU ID\s*:\s*'+str(i)+r'\b',p.stdout)) else 'unknown'
   for pid in ids:
    proc=pathlib.Path('/proc')/pid
    try:
     env=(proc/'environ').read_bytes().split(b'\0')
     if ('MEGAMOE_TEST_RUN_ID='+CFG['run_id']).encode() not in env or ('MEGAMOE_TEST_ROOT='+CFG['root']).encode() not in env:return 'external'
    except FileNotFoundError:continue
    except OSError:return 'unknown'
   return 'owned'
  except Exception:return 'unknown'
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(check,range(8)))
code='CFG='+repr(CFG)+'\n'+SUPERVISOR
shell='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; python3 -'
log=pathlib.Path('/tmp')/(CFG['run_id']+'-'+str(CFG['node'])+'-'+CFG['label']+'.json')
with log.open('w') as output:
 proc=subprocess.Popen(['docker','exec','-i','deepep_test','bash','-lc',shell],stdin=subprocess.PIPE,stdout=output,stderr=subprocess.DEVNULL,text=True)
 proc.stdin.write(code);proc.stdin.close()
 observed=[];interference_events=[];monitor_started=time.monotonic();end=time.monotonic()+CFG['timeout']+25;next_check=time.monotonic()+8
 while proc.poll() is None and time.monotonic()<end:
  if time.monotonic()>=next_check:
   states=external()
   if any(x in ['external','unknown'] for x in states):
    observed=states
    event={'elapsed_seconds':round(time.monotonic()-monitor_started,3),'states':states}
    interference_events.append(event)
    with log.with_suffix('.interference.jsonl').open('a') as stream:stream.write(json.dumps(event)+'\n')
   next_check=time.monotonic()+10
  time.sleep(.5)
 try:proc.wait(timeout=20)
 except subprocess.TimeoutExpired:proc.terminate();proc.wait(timeout=10)
try:r=json.loads(log.read_text().strip().splitlines()[-1])
except Exception:r={'node':CFG['node'],'rc':proc.returncode,'owned_remaining':None,'report_missing':True}
if any(x in ['external','unknown'] for x in observed):r['interference']=observed
r['monitor_policy']='record_only_after_launch'
r['interference_events']=interference_events
print(json.dumps(r))
