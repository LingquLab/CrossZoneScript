"""在任务私有安装中运行 PR271 或官方 HCCL；16 个 rank 就绪并空闲后才允许执行。"""
import argparse,concurrent.futures,fcntl,hashlib,json,os,re,shlex,shutil,signal,socket,subprocess,sys,time,uuid
from pathlib import Path
ROOT=Path('/root/.cache/tilexr-pr271-f0e03742/build-1')
APP=ROOT/'qualification-aiv-only';RESULTS=APP/'results'
HOSTS=('141.62.19.18','141.62.19.63');PYTHON='/home/x00503911/miniconda3/bin/python3'
STOCK=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test/bin/all_reduce_test')
STOCK_SHA='63a52d7c817b4713fa04f3e4243768fd37c719118299ec2acca502ea4243ce93'
CANN=Path('/usr/local/Ascend/cann-9.2.0');BENCH=ROOT/'pr271_benchmark'
BENCH_SHA='cd5bd14dc747038833b36df23d27bdd7e59928d9b117ce97c6dbcf837e31c0d4'
def save(path,value):
 temporary=path.with_name(path.name+'.tmp');temporary.write_text(json.dumps(value,indent=2));temporary.replace(path)
def runpath(run_id):
 assert re.fullmatch(r'pr271-\d{8}T\d{6}-[0-9a-f]{8}',run_id or '')
 return RESULTS/run_id
def environment():
 captured=subprocess.check_output(['/bin/bash','--noprofile','--norc','-c','source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1\nexec /usr/bin/env -0'],timeout=20)
 env={k:v for k,v in os.environ.items() if not k.startswith(('TILEXR_','HCCL_'))}
 for item in captured.split(b'\0'):
  if b'=' in item:
   k,v=item.decode().split('=',1)
   if k in ('PATH','LD_LIBRARY_PATH','PYTHONPATH') or k.startswith(('ASCEND_','CANN_','TOOLCHAIN_')):env[k]=v
 env['LD_LIBRARY_PATH']='/usr/local/mpich-4.1.3/lib:/usr/local/Ascend/driver/lib64/driver:'+env.get('LD_LIBRARY_PATH','')
 return env
def inventory():
 def one(device):
  try:p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
  except subprocess.TimeoutExpired:return {'device':device,'idle':False,'probe_error':'TimeoutExpired'}
  ids=sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout))));known=bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout))
  return {'device':device,'pids':ids,'recognized':known,'exit':p.returncode,'idle':p.returncode==0 and known and not ids}
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(8)))
 return {'idle':all(r['idle'] for r in rows),'devices':rows}
def owned(run):
 marker=('BENCHMARK_PR271_RUN='+str(run)).encode();result=[]
 for p in Path('/proc').glob('[0-9]*'):
  try:
   env=(p/'environ').read_bytes().split(b'\0');cmd=(p/'cmdline').read_bytes().split(b'\0');exe=(p/'exe').resolve()
   rank_runner=str(APP/'run.py').encode() in cmd and b'--rank' in cmd and run.name.encode() in cmd
   marked=marker in env and (exe==BENCH.resolve() or exe==STOCK.resolve() or exe.name=='msprof')
   fields=(p/'stat').read_text().rsplit(')',1)[1].split()
   if (rank_runner or marked) and fields[0]!='Z':result.append({'pid':int(p.name),'start_ticks':fields[19]})
  except (OSError,ValueError):pass
 return result
def cleanup(run):
 for sig in (signal.SIGTERM,signal.SIGKILL):
  for item in owned(run):
   try:
    p=Path('/proc',str(item['pid']),'stat')
    if p.read_text().rsplit(')',1)[1].split()[19]==item['start_ticks']:os.kill(item['pid'],sig)
   except OSError:pass
  until=time.monotonic()+3
  while owned(run) and time.monotonic()<until:time.sleep(.1)
 return {'remaining_task_processes':owned(run)}
def host_action(args):
 if args.host_action=='resources':return inventory()
 if args.host_action=='inspect':
  assert hashlib.sha256(BENCH.read_bytes()).hexdigest()==BENCH_SHA and hashlib.sha256(STOCK.read_bytes()).hexdigest()==STOCK_SHA
  proof=json.loads((ROOT/'build-result.json').read_text());assert proof['status']=='PASS' and proof['real_target_kernel_compilation']
  return {'status':'VERIFIED','stock_sha256':STOCK_SHA,'benchmark_sha256':BENCH_SHA,'rootinfo_sha256':hashlib.sha256(Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest(),'cases':proof['cases']}
 run=runpath(args.run_id)
 if args.host_action=='prepare':
  run.mkdir(mode=0o700,parents=True,exist_ok=False);(run/'profiles').mkdir()
  save(run/'config.json',{'implementation':args.implementation,'bytes':args.bytes,'mode':args.mode,'profile_hccl':args.profile_hccl,'timeout':args.timeout})
  return {'status':'PREPARED'}
 if args.host_action=='ready':return {'ready':len(list(run.glob('rank-*.ready.json'))),'blocked':[json.loads(p.read_text()) for p in run.glob('rank-*.blocked.json')]}
 if args.host_action=='native-results':
  node=json.loads((ROOT/'build-result.json').read_text())['node'];config=json.loads((run/'config.json').read_text());rows=[]
  for rank in range(node*8,node*8+8):
   out=run/('rank-'+str(rank)+'.stdout');err=run/('rank-'+str(rank)+'.stderr')
   text=out.read_text(errors='replace') if out.is_file() else '';errors=err.read_text(errors='replace') if err.is_file() else ''
   matches=re.findall(r'^PR271_RESULT (.+)$',text,re.M)
   row={'rank':rank,'native_error_lines':[line[:300] for line in (text+'\n'+errors).splitlines() if re.search(r'hccl interface return err|Error:|PR271_FAILURE|Traceback',line)][:3]}
   if matches:
    assert len(matches)==1;row['result']=json.loads(matches[0])
   rows.append(row)
  algorithms=[];aiv=[]
  if config['implementation']=='hccl':
   for path in (run/('plog-rank-'+str(node*8))).glob('**/plog-*.log'):
    if path.stat().st_size>20000000:continue
    for line in path.read_text(errors='replace').splitlines():
     for name in re.findall(r'algName\[([^]]+)\]',line):
      if name not in algorithms:algorithms.append(name)
     if re.search(r'AivKernel|kernelName.*[Aa][Ii][Vv]|algName\[[^]]*[Aa][Ii][Vv]',line) and len(aiv)<3:aiv.append(line[-400:])
  return {'ranks':rows,'algorithms':algorithms[:5],'aiv_log_evidence':aiv}
 if args.host_action=='go':(run/'GO').write_text('GO\n');return {'status':'GO'}
 if args.host_action=='cleanup':return cleanup(run)
 if args.host_action=='audit':return {'remaining_task_processes':owned(run)}
 raise ValueError('Unknown host action')
def call_host(host,action,args):
 command=[PYTHON,str(APP/'run.py'),'--host-action',action,'--bytes',str(args.bytes),'--implementation',args.implementation,'--mode',args.mode,'--timeout',str(args.timeout)]
 if args.profile_hccl:command+=['--profile-hccl']
 if args.run_id:command+=['--run-id',args.run_id]
 if host!=HOSTS[0]:command=['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=8','root@'+host,shlex.join(command)]
 p=subprocess.run(command,capture_output=True,text=True,timeout=45)
 if p.returncode:raise RuntimeError('Host action failed '+host+' '+action+' '+p.stderr[-300:])
 return {'host':host,**json.loads(p.stdout)}
def parallel(action,args):
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(lambda h:call_host(h,action,args),HOSTS))
def rank_main(args):
 run=runpath(args.run_id);rank=int(os.environ['PMI_RANK']);assert 0<=rank<16
 config=json.loads((run/'config.json').read_text());device=rank%8
 probe=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
 idle=probe.returncode==0 and bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',probe.stdout)) and not re.search(r'Process id\s*:\s*\d+',probe.stdout)
 if not idle:save(run/('rank-'+str(rank)+'.blocked.json'),{'rank':rank,'device':device});return 75
 proof=json.loads((ROOT/'build-result.json').read_text());case=next(r for r in proof['cases'] if r['total_bytes_per_rank']==config['bytes']);prefix=Path(case['prefix'])
 assert hashlib.sha256((prefix/'lib64/libtilexr-collectives.so').read_bytes()).hexdigest()==case['library_sha256']
 assert hashlib.sha256((prefix/'lib64/tilexr/kernels/tilexr_alltoall_mem_kernel.o').read_bytes()).hexdigest()==case['kernel_object_sha256']
 assert hashlib.sha256(BENCH.read_bytes()).hexdigest()==BENCH_SHA and hashlib.sha256(STOCK.read_bytes()).hexdigest()==STOCK_SHA
 profile=run/'profiles'/('rank-'+str(rank))
 native=[str(STOCK),'-b',str(config['bytes']),'-e',str(config['bytes']),'-d','int32','-p','8','-w','20','-n','20','-c','1','-t','1','-a','aiv_only']
 if config['implementation']=='tilexr':command=[str(BENCH),str(config['bytes']),config['mode'],str(profile)]
 elif config['profile_hccl']:
  command=[str(CANN/'bin/msprof'),'--output='+str(profile),'--application='+shlex.join(native),'--task-time=on','--hccl=on','--runtime-api=on','--storage-limit=256MB']
 else:command=native
 save(run/('rank-'+str(rank)+'.ready.json'),{'rank':rank,'device':device,'command':command,'prefix':str(prefix),'profile':str(profile)})
 deadline=time.monotonic()+60
 while not (run/'GO').exists():
  if time.monotonic()>=deadline:return 75
  time.sleep(.05)
 env=environment();env['LD_LIBRARY_PATH']=str(prefix/'lib64')+':'+env['LD_LIBRARY_PATH'];env['BENCHMARK_PR271_RUN']=str(run)
 env.update(TILEXR_COMM_ID='141.62.19.18:32600',TILEXR_ENABLE_IPC='1',TILEXR_IPC_FORCE_CLOS='1',TILEXR_ENABLE_UDMA='0',TILEXR_ENABLE_SDMA='0',TILEXR_ENABLE_CREDIT_IPC='0',TILEXR_ENABLE_CCU_BACKEND='0')
 host=HOSTS[rank//8];interfaces=json.loads(subprocess.check_output(['/usr/sbin/ip','-j','addr','show'],timeout=10));interface=next(v['ifname'] for v in interfaces for a in v.get('addr_info',[]) if a.get('local')==host)
 plog=run/('plog-rank-'+str(rank));plog.mkdir()
 env.update(HCCL_IF_IP=host,HCCL_SOCKET_IFNAME=interface,HCCL_BUFFSIZE='1024',HCCL_CONNECT_TIMEOUT='180',HCCL_EXEC_TIMEOUT='300',ASCEND_PROCESS_LOG_PATH=str(plog))
 for suffix,fd in (('stdout',1),('stderr',2)):
  handle=os.open(run/('rank-'+str(rank)+'.'+suffix),os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.dup2(handle,fd);os.close(handle)
 if config['implementation']=='hccl':
  selected=Path('/etc/hccl_rootinfo-01.json');expected=('1f9d4a69da944e733a43f30d55f2cc440d5a0028bfa596661eadc02c84f5a50b','82a5b10d4649cff0344ec4d254d69d6c7488c5ce74b333dff872e7db0feee8fb')[rank//8]
  assert hashlib.sha256(selected.read_bytes()).hexdigest()==expected
  unshare=shutil.which('unshare');mount=shutil.which('mount');assert unshare and mount
  shell='set -e\n"$1" --bind /etc/hccl_rootinfo-01.json /etc/hccl_rootinfo.json\nshift\nexec "$@"'
  command=[unshare,'--mount','--propagation','private','/bin/bash','--noprofile','--norc','-c',shell,'pr271-hccl-private-topology',mount,*command]
  os.execve(unshare,command,env)
 os.execve(str(BENCH),command,env)
def parse_hccl(text,size):
 headers=[line for line in text.splitlines() if 'aveg_time(us)' in line]
 rows=[line for line in text.splitlines() if re.match(r'^\s*'+str(size)+r'\s*\|',line)]
 assert headers and len(rows)==1,'Native HCCL table not found or ambiguous'
 fields=[v.strip() for v in rows[0].split('|') if v.strip()]
 assert len(fields)==4 and fields[-1]=='success','Native HCCL correctness failed'
 assert not re.search(r'-t auto reset|onlydevicetime.*invalid|accelerator.*invalid',text,re.I)
 return {'native_row':rows[0],'native_header':headers[-1],'native_device_average_us':float(fields[1]),'native_GBps':float(fields[2]),'check':'success'}
def run_one(args):
 args.run_id='pr271-'+time.strftime('%Y%m%dT%H%M%S',time.gmtime())+'-'+uuid.uuid4().hex[:8]
 run=runpath(args.run_id);parallel('prepare',args)
 record={'original_rootinfo':args.original_rootinfo,'status':'RUNNING','run_id':args.run_id,'run_directory':str(run),'implementation':args.implementation,'bytes':args.bytes,'mode':args.mode,'profile_hccl':args.profile_hccl,'kernel_launch_requested':False,'started_unix':time.time()}
 save(run/'result.json',record)
 process=None;ticks=None;started=time.monotonic()
 def interrupted(signum,frame):raise InterruptedError('Task supervisor signal '+str(signum))
 for sig in (signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupted)
 try:
  port=32661 if args.implementation=='tilexr' else 60000
  with socket.socket() as probe:
   probe.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
   try:probe.bind((HOSTS[0],port))
   except OSError:record['blocked_before_go']=True;raise RuntimeError('Communication control port busy before launch')
  command=['/usr/local/mpich-4.1.3/bin/mpirun','-n','16','-ppn','8','-hosts',','.join(HOSTS),'-wdir',str(run),PYTHON,str(APP/'run.py'),'--rank','--run-id',args.run_id]
  env=environment();env['BENCHMARK_PR271_RUN']=str(run)
  with (run/'mpi.stdout').open('wb') as out,(run/'mpi.stderr').open('wb') as err:
   process=subprocess.Popen(command,env=env,stdout=out,stderr=err,stdin=subprocess.DEVNULL,start_new_session=True)
   ticks=Path('/proc',str(process.pid),'stat').read_text().rsplit(')',1)[1].split()[19];record.update(mpi_pid=process.pid,mpi_start_ticks=ticks);save(run/'result.json',record)
   deadline=time.monotonic()+60
   while True:
    ready=parallel('ready',args)
    if any(r['blocked'] for r in ready):record['blocked_before_go']=True;raise RuntimeError('Device busy before rank initialization')
    if all(r['ready']==8 for r in ready):break
    if process.poll() is not None or time.monotonic()>=deadline:raise RuntimeError('Rank ready gate did not converge')
    time.sleep(.2)
   resources=parallel('resources',args)
   if not all(r['idle'] for r in resources):record['blocked_before_go']=True;raise RuntimeError('Device occupancy changed before GO')
   record['kernel_launch_requested']=True;save(run/'result.json',record);parallel('go',args)
   record['mpi_exit']=process.wait(timeout=max(1,args.timeout-(time.monotonic()-started)))
  assert record['mpi_exit']==0,'MPI process failed; inspect rank logs'
  record['native_validation']=parallel('native-results',args)
  rows=[r for node in record['native_validation'] for r in node['ranks']]
  assert sorted(r['rank'] for r in rows)==list(range(16)) and not any(r['native_error_lines'] for r in rows)
  if args.implementation=='hccl':
   record.update(parse_hccl((run/'rank-0.stdout').read_text(errors='replace'),args.bytes))
   record['native_timing_scope']='stock -t1 gated ACL Event interval /20; Host batch elapsed is not used'
  else:
   expected=(20,0,0) if args.mode=='correctness' else (0,20,20)
   for row in rows:
    value=row['result'];assert value['rank']==row['rank'] and value['world']==16 and value['total_bytes']==args.bytes and value['peer_bytes']==args.bytes//16
    assert value['correctness']=='PASS' and value['normal_teardown'] is True
    assert (value['correctness_calls'],value['warmup_calls'],value['measured_calls'])==expected
    assert Path(value['loaded_library']).resolve()==(ROOT/('install-'+str(args.bytes))/'lib64/libtilexr-collectives.so').resolve()
  record['status']='PASS'
 except BaseException as error:record.update(status='FAIL',error_class=type(error).__name__,error=str(error)[:400])
 finally:
  if process is not None and process.poll() is None:
   for sig in (signal.SIGTERM,signal.SIGKILL):
    try:
     if Path('/proc',str(process.pid),'stat').read_text().rsplit(')',1)[1].split()[19]==ticks:os.killpg(process.pid,sig)
     process.wait(timeout=4)
    except (OSError,subprocess.TimeoutExpired):pass
  try:
   record['cleanup']=parallel('cleanup',args)
   assert all(not r['remaining_task_processes'] for r in record['cleanup'])
   after=parallel('inspect',args);record['global_topology_unchanged']=all(r['rootinfo_sha256']==args.original_rootinfo[r['host']] for r in after)
   assert record['global_topology_unchanged']
  except Exception as error:record.update(status='FAIL',cleanup_error=str(error)[:300])
  record['finished_unix']=time.time();save(run/'result.json',record)
 print(json.dumps(record));return 0 if record['status'] in ('PASS','EXECUTED_NEEDS_VALIDATION') else 1

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--bytes',type=int,default=32768);parser.add_argument('--implementation',choices=('tilexr','hccl'),default='tilexr');parser.add_argument('--mode',choices=('correctness','profile'),default='correctness');parser.add_argument('--profile-hccl',action='store_true');parser.add_argument('--timeout',type=int,default=600);parser.add_argument('--run-id');parser.add_argument('--rank',action='store_true');parser.add_argument('--host-action',choices=('resources','inspect','prepare','ready','go','cleanup','audit','native-results'))
 args=parser.parse_args();assert args.bytes in [1024<<i for i in range(8)] and 60<=args.timeout<=900 and os.getuid()==0
 if args.rank:return rank_main(args)
 if args.host_action:print(json.dumps(host_action(args)));return 0
 inspected=parallel('inspect',args);assert all(r['status']=='VERIFIED' for r in inspected)
 args.original_rootinfo={r['host']:r['rootinfo_sha256'] for r in inspected}
 with (APP/'launcher.lock').open('a+') as lock:
  fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
  resources=parallel('resources',args)
  if not all(r['idle'] for r in resources):print(json.dumps({'status':'BUSY_BEFORE_LAUNCH','kernel_launch_requested':False,'resources':resources}));return 75
  return run_one(args)
if __name__=='__main__':raise SystemExit(main())
