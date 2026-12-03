"""Retain one official AIV environment qualification for each requested four-device group."""
import hashlib,json,os,pathlib,re,signal,subprocess,sys,time

prefix=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69')
prior=prefix/'ep16-official-aiv-qualification-20261203/0-1-2-3'
assert 'HcclGetRootInfo failed' in (prior/'rank0.log').read_text()
plog=pathlib.Path('/root/ascend/log/debug/plog/plog-1407966_20261203233842291.log')
assert 'HCCL_CONNECT_TIMEOUT' in plog.read_text() and 'out of range[120, 7200]' in plog.read_text()
base=prefix/'ep16-official-aiv-qualification-valid-params-20261203'
base.mkdir(exist_ok=True)
binary=pathlib.Path('/usr/local/Ascend/cann-9.3.0/tools/hccl_test/bin/all_reduce_test')
probe=prefix/'urma-connect-c8cda59a7ffa'
def emit(x): print(json.dumps(x,ensure_ascii=True),flush=True)
def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
identity={'host':'90.90.93.86','mode':'aiv_only','test':str(binary),'test_sha256':digest(binary),'metadata':{}}
identity['prior_invalid_invocation']={'record':str(prior),'cause':'harness set HCCL_CONNECT_TIMEOUT=60 below SDK minimum120','corrected':'remove harness timeout environment overrides; retain outer process timeout','communication_exercised':False,'environment_failure_established':False}
for name in ('/usr/local/Ascend/driver/version.info','/usr/local/Ascend/firmware/version.info','/usr/local/Ascend/cann-9.3.0/version.cfg','/usr/local/Ascend/driver/topo/950/atlas_850_3.json'):
 p=pathlib.Path(name)
 if p.is_file(): identity['metadata'][name]={'sha256':digest(p),'version':p.read_text(errors='replace')[:2000] if 'topo/' not in name else None}
board=subprocess.run(['npu-smi','info','-t','board','-i','0'],capture_output=True,text=True,timeout=15)
identity['board']=[s.strip() for s in board.stdout.splitlines() if any(v in s for v in ('Firmware Version','Chip Name','Chip Version'))]
(base/'identity.json').write_text(json.dumps(identity))
wrapper=base/'rank.py'
wrapper.write_text('''import json,os,pathlib,sys
rank=int(os.environ['PMI_RANK'])
directory=pathlib.Path(sys.argv[1])
with (directory/('rank%d.log'%rank)).open('wb',buffering=0) as out:
 os.dup2(out.fileno(),1);os.dup2(out.fileno(),2)
 print(json.dumps({'rank':rank,'device':int(os.environ['HCCL_TEST_USE_DEVS'].split(',')[rank]),'pid':os.getpid()}),flush=True)
 os.execv(sys.argv[2],sys.argv[2:])
''')
groups=json.loads(sys.argv[1]) if len(sys.argv)>1 else [[0,1,2,3],[0,4,8,12]]
for devices in groups:
 directory=base/('-'.join(map(str,devices)))
 assert not directory.exists(),'qualification record already exists; read it instead of rerunning'
 check=subprocess.run(['/usr/bin/python3',str(probe/'ops/npu_status.py'),str(probe/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=155)
 report=json.loads(check.stdout)
 emit({'stage':'occupancy','devices':devices,'exit_code':check.returncode,'checked_at':report.get('checked_at'),'summary':report.get('summary')})
 assert check.returncode==0 and report.get('safe_to_use'),'server busy/unknown; no workload launched'
 directory.mkdir()
 env=os.environ.copy()
 for key in list(env):
  if key.startswith(('TILEXR_','UBX_','HCCL_')) or key in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES'): env.pop(key,None)
 env.update(HCCL_TEST_USE_DEVS=','.join(map(str,devices)))
 command=['/usr/local/Ascend/mpich-4.1.3/bin/mpirun','-n','4','/usr/bin/python3',str(wrapper),str(directory),str(binary),'-a','aiv_only','-b','8K','-e','2M','-f','4','-d','fp32','-o','sum','-p','4','-w','1','-n','3','-c','2']
 receipt={'identity':identity,'devices':devices,'command':command,'occupancy':report,'started_at':time.time(),'state':'started'}
 (directory/'receipt.json').write_text(json.dumps(receipt))
 timed_out=False
 with (directory/'launcher.log').open('wb') as out:
  process=subprocess.Popen(command,env=env,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
  receipt['launcher_pid']=process.pid;(directory/'receipt.json').write_text(json.dumps(receipt))
  try: status=process.wait(timeout=170)
  except subprocess.TimeoutExpired:
   timed_out=True;os.killpg(process.pid,signal.SIGTERM)
   try: status=process.wait(timeout=5)
   except subprocess.TimeoutExpired: os.killpg(process.pid,signal.SIGKILL);status=process.wait(timeout=5)
 ranks=[]
 for rank in range(4):
  p=directory/('rank%d.log'%rank);raw=p.read_text(errors='replace') if p.exists() else ''
  relevant=[line for line in raw.splitlines() if re.search(r'check|correct|success|fail|error|mismatch|result',line,re.I)]
  ranks.append({'rank':rank,'device':devices[rank],'log_bytes':len(raw.encode()),'evidence':relevant[-14:],'tail':raw[-1000:]})
 result={**receipt,'state':'exited','exit_code':status,'timed_out':timed_out,'ranks':ranks,'launcher_tail':(directory/'launcher.log').read_text(errors='replace')[-1500:]}
 (directory/'result.json').write_text(json.dumps(result))
 emit({'stage':'official_qualification','devices':devices,'exit_code':status,'timed_out':timed_out,'ranks':ranks,'launcher_tail':result['launcher_tail'],'saved':str(directory)})
 assert status==0 and not timed_out,'official baseline failed; stop operator-side debugging'
 assert not any(re.search(r'\[ERROR\]|\bfailed\b|mismatch|invalid data', '\n'.join(rank['evidence'])+'\n'+rank['tail'],re.I) for rank in ranks),'official test reported a failure; stop operator-side debugging'
 # Correctness is assessed from the retained per-rank evidence, never from exit alone.
 if any(not rank['evidence'] for rank in ranks):
  emit({'stage':'correctness_evidence','state':'requires_log_assessment'})
  break
emit({'stage':'identity','identity':identity})
