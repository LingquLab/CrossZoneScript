"""Run the compiled CANN9.2.2 candidate after the preceding 9.3 test has exited and idle10s."""
import json, os, subprocess, sys
from pathlib import Path

REMOTE = r'''
import concurrent.futures,hashlib,json,os,pathlib,re,shutil,signal,socket,subprocess,time
JOB='ma-job-4a055577-8d4d-4c2e-a34c-d063605b2f9b'
assert os.environ.get('MA_JOB_NAME')==JOB and os.environ.get('VC_TASK_INDEX')=='0'
REV='9342d6dac601b000d0c1caebe97956cceb17c0bf'
RUN='full5-9342d6d-cann922-bs32-i1'
ROOT=pathlib.Path('/tmp/tilexr/hapi-dhp')/JOB/'cann922-9342d6d'
BASE=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/20261221_174718_'+JOB)
CASE=BASE/RUN
PREVIOUS=BASE/'full5-99f2e41-cann930-bs32-i3'
SRC=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/repos/DeepGEMM-Ascend-cann922-9342d6d')
SDK=pathlib.Path('/usr/local/Ascend/cann-9.2.2')
BUILD=ROOT/'build/pooled_full5'
NODES=[('10.129.106.45',30087),('10.129.107.64',30088),('10.129.107.153',30091),('10.129.108.218',30092),('10.129.105.119',30096),('10.129.105.85',30097),('10.129.105.57',30098),('10.129.110.246',30099)]
EXPECTED={'full5_distributed.o':'ffbc29be5a4661eac361b454a9d7b2e5237806107f573f7311d3eb63f5a2bf96','full5_distributed_profiled.o':'887a2c99495808f081666a93ee08671c76be543928aafe916495b6dbcd452394','full5_distributed_host':'ac2ae672126794caa1759c9726d127d5a248e5b38e116be4921685a38c92a573'}
def sha(p):
 h=hashlib.sha256()
 with pathlib.Path(p).open('rb') as f:
  for b in iter(lambda:f.read(4*1024*1024),b''):h.update(b)
 return h.hexdigest()
assert all(sha(BUILD/n)==v for n,v in EXPECTED.items()), 'Compiled artifacts changed'
candidate=BASE/'cann922-9342d6d'
compiled=json.loads((candidate/'nodes/worker-0/results/build_result_attempt2.json').read_text())
assert compiled['status']=='COMPILE_PASS' and compiled['revision']==REV
def check_connection(i):
 if i==0:return {'worker':0,'ok':True}
 ip,port=NODES[i]
 command=['ssh','-F','/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new','-p',str(port),'root@'+ip,'python3 -']
 probe="import json,os;print(json.dumps([os.environ.get('MA_JOB_NAME'),os.environ.get('VC_TASK_INDEX')]))"
 for attempt in range(2):
  try:
   p=subprocess.run(command,input=probe,capture_output=True,text=True,timeout=25)
   ok=p.returncode==0 and any(line.strip()==json.dumps([JOB,str(i)]) for line in p.stdout.splitlines())
   if ok:return {'worker':i,'ok':True}
   error=p.stderr.splitlines()[-1][:160] if p.stderr else 'Worker identity check failed'
  except subprocess.TimeoutExpired:error='SSH command timeout'
  if attempt==0:time.sleep(3)
 return {'worker':i,'ok':False,'error':error}
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
 connections=list(pool.map(check_connection,range(8)))
if not all(x['ok'] for x in connections):
 print(json.dumps({'status':'BLOCKED','stage':'worker_ssh','workers':connections,'npu_started':False}))
 raise SystemExit(1)
CASE.mkdir(parents=True,exist_ok=True)
claim=CASE/'execution-claim.json'
with claim.open('x') as f:json.dump({'run_id':RUN,'revision':REV,'phase':'DISTRIBUTION','npu_started':False},f)
env=json.loads((candidate/'build-env.json').read_text())
(CASE/'environment.json').write_text(json.dumps(env)+'\n')
published=CASE/'artifacts';published.mkdir()
for name,digest in EXPECTED.items():
 shutil.copy2(BUILD/name,published/name)
 assert sha(published/name)==digest
NODE=r"""import hashlib,json,os,pathlib,re,shutil,signal,subprocess,tarfile,time
assert os.environ.get('MA_JOB_NAME')==C['job'] and os.environ.get('VC_TASK_INDEX')==str(C['index'])
root=pathlib.Path(C['root']);sdk=pathlib.Path('/usr/local/Ascend/cann-9.2.2');build=root/'build/pooled_full5';case=pathlib.Path(C['case']);i=C['index']
def sha(p):
 h=hashlib.sha256()
 with pathlib.Path(p).open('rb') as f:
  for b in iter(lambda:f.read(4*1024*1024),b''):h.update(b)
 return h.hexdigest()
env=dict(os.environ,**json.loads((case/'environment.json').read_text()),TILEXR_TEST_RUN_ID=C['run_id'])
if C['mode']=='setup':
 assert (sdk/'bin/bisheng').is_file() and (sdk/'lib64/libascendcl.so').is_file()
 if i!=0:
  build.mkdir(parents=True,exist_ok=True)
  for name,digest in C['expected'].items():
   target=build/name
   if target.exists():
    assert sha(target)==digest,'Existing worker artifact differs'
   else:
    tmp=target.with_name(target.name+'.part');shutil.copy2(pathlib.Path(C['published'])/name,tmp)
    assert sha(tmp)==digest;tmp.rename(target)
 assert all(sha(build/n)==v for n,v in C['expected'].items())
 p=subprocess.run(['ldd',str(build/'full5_distributed_host')],capture_output=True,text=True,env=env,timeout=15)
 assert p.returncode==0 and 'not found' not in p.stdout and '/cann-9.3' not in p.stdout and '/cann-9.2.2/' in p.stdout,'Runtime dependency mismatch'
 print(json.dumps({'worker':i,'ready':True}));raise SystemExit(0)
if C['mode']=='idle':
 p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
 empty={int(x) for x in re.findall(r'No running processes found in NPU (\d+)',p.stdout)}
 health={};util={};device=None
 for line in p.stdout.splitlines():
  q=[s.strip() for s in line.split('|')]
  if len(q)>=6 and q[1].isdigit() and q[2].startswith('Ascend'):device=int(q[1]);health[device]=q[3]
  elif device is not None and len(q)>=6 and not q[1] and not q[2] and q[4]:
   try:util[device]=int(q[4].split()[0])
   except ValueError:pass
 ok=p.returncode==0 and empty==set(range(8)) and set(health)==set(range(8)) and all(v=='OK' for v in health.values()) and set(util)==set(range(8)) and all(v==0 for v in util.values())
 print(json.dumps({'worker':i,'idle':ok,'empty_devices':len(empty),'util':util}));raise SystemExit(0)
assert C['mode']=='run'
parent=case/'nodes'/('worker-'+str(i));parent.mkdir(parents=True,exist_ok=True)
args=['python3',str(pathlib.Path(C['source'])/'tests/megamoe_pooled/run_full5_distributed.py'),'--nnodes','8','--node-rank',str(i),'--build-dir',str(build),'--log-dir',str(parent),'--master-addr','10.129.106.45','--master-port','29700','--domain','1','--tokens','32','--local-experts','6','--topk','6','--shared','1','--verify','1','--profile','0','--warmup','5','--iterations','25','--clock-align','1','--cold-l2','1','--timeout','300']
def owned():
 found=[]
 for d in pathlib.Path('/proc').iterdir():
  if not d.name.isdigit() or int(d.name)==os.getpid():continue
  try:
   e=(d/'environ').read_bytes().split(b'\0');cmd=(d/'cmdline').read_bytes().split(b'\0')
   if ('TILEXR_TEST_RUN_ID='+C['run_id']).encode() not in e:continue
   if str(build/'full5_distributed_host').encode() not in cmd and str(pathlib.Path(C['source'])/'tests/megamoe_pooled/run_full5_distributed.py').encode() not in cmd:continue
   start=(d/'stat').read_text().rsplit(')',1)[1].split()[19];found.append((int(d.name),start))
  except (OSError,IndexError):pass
 return found
def cleanup():
 for sig,delay in [(signal.SIGTERM,3),(signal.SIGKILL,1)]:
  records=owned()
  for pid,start in records:
   try:
    if (pid,start) in owned() and os.getpgid(pid)==pid:os.killpg(pid,sig)
   except ProcessLookupError:pass
  if records:time.sleep(delay)
 return owned()
code=1
try:
 with (parent/'launcher.stdout').open('wb') as out,(parent/'launcher.stderr').open('wb') as err:
  p=subprocess.Popen(args,cwd=C['source'],env=env,stdin=subprocess.DEVNULL,stdout=out,stderr=err,start_new_session=True)
  try:code=p.wait(timeout=330)
  except subprocess.TimeoutExpired:code=124
finally:remaining=cleanup()
files=list(parent.glob('*/result.json'));result=json.loads(files[0].read_text()) if len(files)==1 else {}
ok=code==0 and result.get('status')=='PASS' and not remaining
row={'worker':i,'pass':ok,'launcher_exit':code,'owned_remaining':len(remaining),'result':result}
if not ok:
 row['error']=str(result.get('reason','Launcher result absent'))[:180]
(parent/'node-result.json').write_text(json.dumps(row,indent=2)+'\n');print(json.dumps(row,separators=(',',':')))
raise SystemExit(0 if ok else 1)
"""
def invoke(index,mode):
 cfg={'index':index,'mode':mode,'job':JOB,'root':str(ROOT),'case':str(CASE),'source':str(SRC),'expected':EXPECTED,'run_id':RUN,'published':str(published)}
 argv=['python3','-'] if index==0 else ['ssh','-F','/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new','-p',str(NODES[index][1]),'root@'+NODES[index][0],'python3 -']
 try:
  p=subprocess.run(argv,input='C='+repr(cfg)+'\n'+NODE,capture_output=True,text=True,timeout=370 if mode=='run' else 240)
  path=CASE/(mode+'-worker'+str(index));path.with_suffix('.stdout').write_text(p.stdout);path.with_suffix('.stderr').write_text(p.stderr)
  rows=[json.loads(s) for s in p.stdout.splitlines() if s.startswith('{')]
  return rows[-1] if rows else {'worker':index,'pass':False,'error':p.stderr.splitlines()[-1][:200] if p.stderr else 'No structured result'}
 except subprocess.TimeoutExpired:return {'worker':index,'pass':False,'error':'Node operation deadline reached; inspect ownership before retry'}
def all_nodes(mode):
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(lambda i:invoke(i,mode),range(8)))
report={'run_id':RUN,'revision':REV,'tokens':32,'world':64,'case_path':str(CASE),'npu_started':False}
try:
 setup=all_nodes('setup');report['setup']=setup;assert all(x.get('ready') for x in setup),'Distribution/runtime validation failed'
 # The prior run has priority; wait for its terminal shared report before launching.
 wait_deadline=time.monotonic()+1500
 while time.monotonic()<wait_deadline:
  previous=PREVIOUS/'cluster-result.json'
  prior_claim=PREVIOUS/'execution-claim.json'
  if previous.is_file() and prior_claim.is_file():
   prior=json.loads(previous.read_text())
   state=json.loads(prior_claim.read_text())
   if prior.get('status') in ('PASS','FAIL') and state.get('phase')==prior['status']:break
  time.sleep(3)
 else:raise RuntimeError('9.3 run terminal state not confirmed; candidate distribution complete')
 stable=None;deadline=time.monotonic()+900
 while time.monotonic()<deadline:
  samples=all_nodes('idle');now=time.monotonic()
  if all(x.get('idle') for x in samples):
   stable=now if stable is None else stable
   if now-stable>=10:break
  else:stable=None
  time.sleep(2)
 else:raise RuntimeError('Idle10s gate did not pass within900s; no NPU test launched')
 report['idle_stable_seconds']=round(now-stable,2)
 with socket.socket() as s:s.bind(('10.129.106.45',29701))
 claim.write_text(json.dumps({'run_id':RUN,'revision':REV,'phase':'RUNNING','npu_started':True})+'\n')
 report['npu_started']=True;start=time.monotonic();results=all_nodes('run');report['npu_window_seconds']=round(time.monotonic()-start,2)
 report['nodes']=[{k:x[k] for k in ['worker','pass','launcher_exit','owned_remaining','error'] if k in x} for x in results]
 post=all_nodes('idle');report['post_idle']=all(x.get('idle') for x in post)
 assert all(x.get('pass') for x in results) and report['post_idle'],'Native EP64 case failed or cleanup/idle unconfirmed'
 ranks=[rank for x in results for rank in x['result']['ranks']];assert sorted(ranks)==list(range(64))
 summary=results[0]['result'].get('summary',{})
 verification=summary.get('FULL5_VERIFY',[]);assert len(verification)==2 and all('status=PASS' in s for s in verification),'Missing two global accuracy epochs'
 report['verify']=verification;report['benchmark']=summary.get('FULL5_BENCH_SUMMARY',[]);report['status']='PASS'
except Exception as exc:report.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:300])
(CASE/'cluster-result.json').write_text(json.dumps(report,indent=2)+'\n')
claim.write_text(json.dumps({'run_id':RUN,'phase':report['status'],'npu_started':report['npu_started']})+'\n')
brief={k:report[k] for k in ['status','run_id','revision','world','tokens','case_path','idle_stable_seconds','npu_started','npu_window_seconds','nodes','post_idle','verify','benchmark','error'] if k in report}
if report['status']!='PASS':brief['setup']=report.get('setup',[])
print(json.dumps(brief,separators=(',',':')))
raise SystemExit(0 if report['status']=='PASS' else 1)
'''

def main():
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    argv=[str(ssh),'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=accept-new','-i','C:/Users/d00943142/.ssh/public_huabei3_fp8.pem','-p','31139','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
    log=Path.cwd()/'cann922-bs32';log.mkdir(exist_ok=True)
    probe=argv[:-1]+['hostname']
    try:
        check=subprocess.run(probe,input='',capture_output=True,text=True,timeout=25)
        (log/'gateway-probe.stdout').write_text(check.stdout,encoding='utf-8')
        (log/'gateway-probe.stderr').write_text(check.stderr,encoding='utf-8')
        if check.returncode or 'hyperinstance-fkkcr-00008' not in check.stdout.splitlines():
            print(json.dumps({'status':'BLOCKED','stage':'gateway_ssh','ssh_exit':check.returncode,'error':check.stderr[-250:],'npu_started':False}),file=sys.stderr)
            return 1
    except subprocess.TimeoutExpired:
        print(json.dumps({'status':'BLOCKED','stage':'gateway_ssh','error':'SSH hostname command timed out after 25s','npu_started':False}),file=sys.stderr)
        return 1
    try:
        p=subprocess.run(argv,input=REMOTE,capture_output=True,text=True,timeout=3350)
    except subprocess.TimeoutExpired:
        print(json.dumps({'status':'UNKNOWN','stage':'remote_execution','error':'Remote deadline reached; inspect persisted claim before retry'}),file=sys.stderr)
        return 1
    (log/'stdout.log').write_text(p.stdout,encoding='utf-8');(log/'stderr.log').write_text(p.stderr,encoding='utf-8')
    for line in p.stdout.splitlines():
        if line.startswith('{'):
            print(line)
            if p.returncode:print(line[:3000],file=sys.stderr)
    if p.returncode and not any(s.startswith('{') for s in p.stdout.splitlines()):print(p.stderr[-800:],file=sys.stderr)
    return p.returncode

if __name__=='__main__':raise SystemExit(main())
