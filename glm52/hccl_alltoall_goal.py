RANK_SOURCE='"""MPI rank wrapper: pin the installed binary and log each rank before exec."""\nimport hashlib,json,os,re,subprocess,time\nfrom pathlib import Path\nRUN=Path(__file__).resolve().parent\nconfig=json.loads((RUN/\'config.json\').read_text())\nrank=int(next(os.environ[key] for key in (\'PMI_RANK\',\'PMIX_RANK\',\'OMPI_COMM_WORLD_RANK\') if key in os.environ))\nassert 0<=rank<16\nlocal_rank=rank%8;host=config[\'hosts\'][rank//8]\nbinary=Path(config[\'binary\']);assert hashlib.sha256(binary.read_bytes()).hexdigest()==config[\'binary_sha256\']\nprobe=subprocess.run([\'npu-smi\',\'info\',\'-t\',\'proc-mem\',\'-i\',str(local_rank)],capture_output=True,text=True,timeout=10)\npids=sorted(set(int(value) for value in re.findall(r\'Process id\\s*:\\s*(\\d+)\',probe.stdout)))\nrecognized=bool(re.search(r\'NPU ID\\s*:\\s*\'+str(local_rank)+r\'(?:\\s|$)\',probe.stdout))\nif probe.returncode!=0 or not recognized or pids:\n (RUN/(\'rank-\'+str(rank)+\'.busy.json\')).write_text(json.dumps({\'rank\':rank,\'device\':local_rank,\'pids\':pids,\'probe_exit\':probe.returncode}))\n raise SystemExit(47)\nnet=json.loads(subprocess.check_output([\'ip\',\'-j\',\'addr\',\'show\'],timeout=5))\ninterfaces=[item[\'ifname\'] for item in net if any(address.get(\'local\')==host for address in item.get(\'addr_info\',[]))]\nassert len(interfaces)==1\nlogs=RUN/(\'plog-rank-\'+str(rank));logs.mkdir(mode=0o700)\nenv=dict(os.environ);env.update(HCCL_IF_IP=host,HCCL_SOCKET_IFNAME=interfaces[0],HCCL_CONNECT_TIMEOUT=\'180\',HCCL_EXEC_TIMEOUT=\'300\',ASCEND_PROCESS_LOG_PATH=str(logs),BENCHMARK_HCCL_RUN=str(RUN))\ncommand=[str(binary),\'-b\',\'805224448\',\'-e\',\'805224448\',\'-d\',\'int32\',\'-p\',\'8\',\'-w\',\'0\',\'-n\',\'20\',\'-c\',\'1\',\'-t\',\'0\',\'-a\',\'aicpu_ts\']\nstart=Path(\'/proc/self/stat\').read_text().rsplit(\')\',1)[1].split()[19]\nrecord={\'rank\':rank,\'local_rank\':local_rank,\'host\':host,\'pid\':os.getpid(),\'start_ticks\':start,\'command\':command,\'accelerator\':\'aicpu_ts\',\'timing_scope\':\'stock hccltest -t 0; AllToAll ACL event interval; may include host submission gaps\',\'input_bytes_per_rank\':805224448,\'bytes_per_peer\':50326528,\'nonself_bytes_per_rank\':754897920,\'iterations\':20,\'warmup\':0,\'socket_interface\':interfaces[0],\'started_unix\':time.time()}\n(RUN/(\'rank-\'+str(rank)+\'.started.json\')).write_text(json.dumps(record))\nout=os.open(RUN/(\'rank-\'+str(rank)+\'.stdout\'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)\nerr=os.open(RUN/(\'rank-\'+str(rank)+\'.stderr\'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)\nos.dup2(out,1);os.dup2(err,2);os.close(out);os.close(err)\nos.execve(str(binary),command,env)\n'
REMOTE='"""Task-owned HCCL preparation, CPU occupancy checks, MPI launch, and cleanup."""\nimport concurrent.futures,hashlib,json,os,re,signal,subprocess,time\nfrom pathlib import Path\nWORK=Path(\'/root/.cache/benchmark-opt-f0e03742/768m7k16p-1\')\nRUN=WORK/task_config[\'run_id\']\nBINARY=Path(\'/usr/local/Ascend/cann-9.2.0/tools/hccl_test/bin/alltoall_test\')\nEXPECTED=\'1b5011cb4c160af0ac89904686e15664ee20617f029491be1d6141996b80c665\'\nassert os.getuid()==0 and node in (0,1) and hashlib.sha256(BINARY.read_bytes()).hexdigest()==EXPECTED\n\ndef occupancy():\n def one(device):\n  try:\n   p=subprocess.run([\'npu-smi\',\'info\',\'-t\',\'proc-mem\',\'-i\',str(device)],capture_output=True,text=True,timeout=10)\n   pids=sorted(set(int(x) for x in re.findall(r\'Process id\\s*:\\s*(\\d+)\',p.stdout)))\n   valid=p.returncode==0 and bool(re.search(r\'NPU ID\\s*:\\s*\'+str(device)+r\'(?:\\s|$)\',p.stdout))\n   return {\'device\':device,\'pids\':pids,\'available\':valid and not pids,\'probe_exit\':p.returncode}\n  except subprocess.TimeoutExpired:return {\'device\':device,\'available\':False,\'error_class\':\'TimeoutExpired\'}\n with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(one,range(8)))\n return {\'kernel_launch\':False,\'devices\':devices,\'available\':all(d[\'available\'] for d in devices)}\n\ndef owned():\n result=[];marker=(\'BENCHMARK_HCCL_RUN=\'+str(RUN)).encode()\n for path in Path(\'/proc\').glob(\'[0-9]*\'):\n  try:\n   if marker not in (path/\'environ\').read_bytes().split(bytes([0])):continue\n   if (path/\'exe\').resolve()!=BINARY.resolve():continue\n   fields=(path/\'stat\').read_text().rsplit(\')\',1)[1].split()\n   if fields[0]!=\'Z\':result.append({\'pid\':int(path.name),\'start_ticks\':fields[19]})\n  except (OSError,ValueError):pass\n return result\n\ndef cleanup():\n signalled=[]\n for sig in (signal.SIGTERM,signal.SIGKILL):\n  for row in owned():\n   try:\n    now=Path(\'/proc\',str(row[\'pid\']),\'stat\').read_text().rsplit(\')\',1)[1].split()[19]\n    if now==row[\'start_ticks\']:os.kill(row[\'pid\'],sig);signalled.append(row[\'pid\'])\n   except (OSError,ValueError):pass\n  deadline=time.monotonic()+3\n  while owned() and time.monotonic()<deadline:time.sleep(0.1)\n return {\'signalled_task_pids\':sorted(set(signalled)),\'remaining_task_processes\':owned(),\'kernel_launch\':False}\n\ndef prepare():\n RUN.mkdir(mode=0o700,exist_ok=False)\n config=dict(task_config,binary=str(BINARY),binary_sha256=EXPECTED)\n (RUN/\'config.json\').write_text(json.dumps(config));(RUN/\'rank_runner.py\').write_text(rank_source)\n assert hashlib.sha256((RUN/\'rank_runner.py\').read_bytes()).hexdigest()==hashlib.sha256(rank_source.encode()).hexdigest()\n original=Path(\'/etc/hccl_rootinfo.json\')\n (RUN/\'system-config-proof.json\').write_text(json.dumps({\'rootinfo_sha256\':hashlib.sha256(original.read_bytes()).hexdigest()}))\n source=Path(\'/usr/local/Ascend/cann-9.2.0/tools/hccl_test/opbase_test/hccl_alltoall_rootinfo_test.cc\')\n source_text=source.read_text()\n assert hashlib.sha256(source.read_bytes()).hexdigest()==\'f56dc63d0edb8ee979f3f23acdd2e02416662347a52e9897e9d6e9a9a5503957\'\n assert \'sendCount_ = data->count / rank_size;\' in source_text and \'recvCount_ = data->count / rank_size;\' in source_text\n assert all(value in source_text for value in (\'aclrtRecordEvent(start_event\',\'aclrtRecordEvent(end_event\',\'aclrtEventElapsedTime\'))\n proof={\'source_sha256\':hashlib.sha256(source.read_bytes()).hexdigest(),\'input_bytes_per_rank\':805224448,\'int32_count_per_peer\':12581632,\'bytes_per_peer\':50326528,\'only_device_exec_time_flag\':0,\'acl_event_interval_present\':True,\'only_device_exec_time_symbol_used_by_alltoall\':(\'only_device_exec_time\' in source_text)}\n (RUN/\'timing-contract.json\').write_text(json.dumps(proof))\n return {\'status\':\'PREPARED\',\'node\':node,\'kernel_launch\':False,\'binary_sha256\':EXPECTED,\'run\':str(RUN),\'timing_contract\':proof}\n\ndef launch():\n assert node==0\n current=occupancy();(RUN/\'prelaunch-resources.json\').write_text(json.dumps(current))\n if not current[\'available\']:return {\'status\':\'BUSY\',\'kernel_launch_requested\':False,\'resources\':current}\n setup=\'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1\\nexec /usr/bin/env -0\'\n captured=subprocess.run([\'/bin/bash\',\'--noprofile\',\'--norc\',\'-c\',setup],capture_output=True,timeout=15,check=True).stdout\n env={key:value for key,value in os.environ.items() if not key.startswith((\'TILEXR_\',\'HCCL_\'))}\n for entry in captured.split(bytes([0])):\n  if b\'=\' in entry:\n   key,value=entry.decode().split(\'=\',1)\n   if key in (\'PATH\',\'LD_LIBRARY_PATH\',\'PYTHONPATH\') or key.startswith((\'ASCEND_\',\'CANN_\',\'TOOLCHAIN_\')):env[key]=value\n env[\'LD_LIBRARY_PATH\']=\'/usr/local/mpich-4.1.3/lib:/usr/local/Ascend/driver/lib64/driver:\'+env.get(\'LD_LIBRARY_PATH\',\'\')\n env.update(HCCL_CONNECT_TIMEOUT=\'180\',HCCL_EXEC_TIMEOUT=\'300\',BENCHMARK_HCCL_RUN=str(RUN),PYTHONUNBUFFERED=\'1\')\n command=[\'/usr/local/mpich-4.1.3/bin/mpirun\',\'-n\',\'16\',\'-ppn\',\'8\',\'-hosts\',\',\'.join(task_config[\'hosts\']),\'-wdir\',str(RUN),\'/home/x00503911/miniconda3/bin/python3\',str(RUN/\'rank_runner.py\')]\n record={\'status\':\'FAIL\',\'kernel_launch_requested\':True,\'command\':command,\'started_unix\':time.time(),\'timeout_seconds\':600}\n process=None;start_ticks=None\n def interrupted(signum,frame):raise InterruptedError(\'Owned HCCL supervisor interrupted\')\n for sig in (signal.SIGHUP,signal.SIGTERM):signal.signal(sig,interrupted)\n try:\n  with (RUN/\'mpi.stdout\').open(\'wb\') as out,(RUN/\'mpi.stderr\').open(\'wb\') as err:\n   process=subprocess.Popen(command,cwd=RUN,env=env,stdout=out,stderr=err,stdin=subprocess.DEVNULL,start_new_session=True)\n   start_ticks=Path(\'/proc\',str(process.pid),\'stat\').read_text().rsplit(\')\',1)[1].split()[19]\n   record.update(pid=process.pid,start_ticks=start_ticks);(RUN/\'launch.json\').write_text(json.dumps(record))\n   try:record[\'mpi_exit\']=process.wait(timeout=600)\n   except subprocess.TimeoutExpired:record[\'error_class\']=\'TimeoutExpired\'\n except BaseException as error:record[\'error_class\']=type(error).__name__\n finally:\n  if process is not None:\n   for sig in (signal.SIGTERM,signal.SIGKILL):\n    if process.poll() is None:\n     try:\n      current=Path(\'/proc\',str(process.pid),\'stat\').read_text().rsplit(\')\',1)[1].split()[19]\n      if current==start_ticks:os.killpg(process.pid,sig)\n     except (OSError,ValueError):pass\n     try:process.wait(timeout=3)\n     except subprocess.TimeoutExpired:pass\n   record[\'mpi_exit\']=process.poll()\n  record[\'local_cleanup\']=cleanup();record[\'finished_unix\']=time.time()\n  record[\'status\']=\'MPI_EXITED_SUCCESSFULLY\' if record.get(\'mpi_exit\')==0 and not record[\'local_cleanup\'][\'remaining_task_processes\'] else \'FAIL\'\n  (RUN/\'launch-result.json\').write_text(json.dumps(record))\n return record\n\nif action==\'prepare\':result=prepare()\nelif action==\'resources\':result=occupancy()\nelif action==\'launch\':result=launch()\nelif action==\'cleanup\':result=cleanup()\nelif action==\'audit\':\n proof=json.loads((RUN/\'system-config-proof.json\').read_text());result={\'kernel_launch\':False,\'remaining_task_processes\':owned(),\'system_rootinfo_unchanged\':hashlib.sha256(Path(\'/etc/hccl_rootinfo.json\').read_bytes()).hexdigest()==proof[\'rootinfo_sha256\']}\nelse:raise AssertionError(\'Unknown HCCL task action\')\nprint(json.dumps(result))\n'
"""Equal-input HCCL AICPU AllToAll; use installed CANN binaries after stage 1."""
import argparse,concurrent.futures,contextlib,csv,hashlib,json,logging,math,os,runpy,tempfile,time,uuid,warnings
from pathlib import Path

STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
DESKTOP=Path('C:/Users/l00654177/Desktop/拓扑信息')

def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--resume');parser.add_argument('--session-seconds',type=int,default=3600);args=parser.parse_args()
 active=json.loads((STATE/'alltoall-goal-active.json').read_text(encoding='utf-8'));campaign=Path(active['campaign']);stage1=json.loads((campaign/'goal.json').read_text(encoding='utf-8'))
 assert stage1['status']=='STAGE1_COMPLETE' and stage1['stop_reason'] in ('BANDWIDTH_AT_LEAST_350_GBPS','TWO_CONSECUTIVE_VALID_TESTS_BELOW_350_GBPS')
 run_id=args.resume or 'hccl-aicpu-alltoall-'+time.strftime('%Y%m%dT%H%M%S',time.gmtime())+'-'+uuid.uuid4().hex[:6]
 assert run_id.startswith('hccl-aicpu-alltoall-') and '/' not in run_id and chr(92) not in run_id
 local=DESKTOP/'hccl_aicpu_alltoall'/run_id;local.mkdir(parents=True,exist_ok=bool(args.resume))
 config={'run_id':run_id,'hosts':['141.62.19.18','141.62.19.63'],'ranks':16,'input_bytes_per_rank':805224448,'bytes_per_peer':50326528,'nonself_bytes_per_rank':754897920,'dtype':'int32','iterations':20,'warmup':0,'accelerator':'aicpu_ts','only_device_exec_time':0}
 receipt_path=local/'result.json';receipt=json.loads(receipt_path.read_text(encoding='utf-8')) if receipt_path.is_file() else {'status':'PREPARING','configuration':config,'result_directory':str(local),'campaign':str(campaign),'occupancy_checks':[]}
 session_start=time.monotonic();clients=[]
 save(STATE/'hccl-alltoall-active.json',{'run_id':run_id,'result_directory':str(local),'pid':os.getpid()})
 with (local/'controller.stderr').open('a',encoding='utf-8') as diagnostic,contextlib.redirect_stderr(diagnostic):
  try:
   warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
   access=STATE/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd';helpers=runpy.run_path(str(access))
   with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    futures=[pool.submit(helpers['connect'],host) for host in config['hosts']];errors=[]
    for future in futures:
     try:clients.append(future.result())
     except Exception as error:errors.append(error)
    if errors:raise errors[0]
   for client in clients:client.get_transport().set_keepalive(30)
   def execute(node,action):
    code='node='+repr(node)+chr(10)+'action='+repr(action)+chr(10)+'task_config='+repr(config)+chr(10)+'rank_source='+repr(RANK_SOURCE)+chr(10)+REMOTE
    stdin,stdout,stderr=clients[node].exec_command('python3 -',timeout=660 if action=='launch' else 45)
    stdin.write(code);stdin.flush();stdin.channel.shutdown_write();raw=stdout.read();err=stderr.read();exit_code=stdout.channel.recv_exit_status()
    (local/(str(node)+'-'+action+'.stdout')).write_bytes(raw);(local/(str(node)+'-'+action+'.stderr')).write_bytes(err)
    row={'host':config['hosts'][node],'exit':exit_code}
    if exit_code==0:row['result']=json.loads(raw)
    else:row['stderr_tail']=[line[:350] for line in err.decode(errors='replace').splitlines()[-5:]]
    return row
   def parallel(action):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(lambda node:execute(node,action),range(2)))
   if not args.resume:
    receipt['prepare']=parallel('prepare');assert all(r['exit']==0 and r['result']['status']=='PREPARED' for r in receipt['prepare']);save(receipt_path,receipt)
   assert 'launch' not in receipt,'An earlier launch must be recovered rather than repeated'
   while True:
    deadline=receipt.get('next_check_unix',0)
    while time.time()<deadline:
     if time.monotonic()-session_start>=args.session_seconds:
      receipt['status']='WAITING_FOR_IDLE';save(receipt_path,receipt);print(json.dumps({'status':receipt['status'],'result_directory':str(local),'run_id':run_id,'next_check_unix':deadline}));return
     time.sleep(min(30,max(0,deadline-time.time())))
    resources=parallel('resources');receipt['occupancy_checks'].append({'observed_unix':time.time(),'hosts':resources})
    assert all(row['exit']==0 for row in resources)
    if not all(row['result']['available'] for row in resources):
     receipt.update(status='WAITING_FOR_IDLE',next_check_unix=time.time()+600);save(receipt_path,receipt);continue
    receipt['status']='RUNNING';receipt['next_check_unix']=0;save(receipt_path,receipt)
    started=time.monotonic();candidate=execute(0,'launch');elapsed=time.monotonic()-started
    if candidate['exit']==0 and candidate['result']['status']=='BUSY':
     receipt.setdefault('late_busy_checks',[]).append(candidate);receipt.update(status='WAITING_FOR_IDLE',next_check_unix=time.time()+600);save(receipt_path,receipt);continue
    receipt['launch']=candidate;receipt['test_wall_seconds']=elapsed;break
   receipt['cleanup']=parallel('cleanup');receipt['audit']=parallel('audit');save(receipt_path,receipt)
   assert receipt['launch']['exit']==0 and receipt['launch']['result']['status']=='MPI_EXITED_SUCCESSFULLY','HCCL MPI launch failed; preserve logs and do not repeat it'
   assert all(r['exit']==0 and not r['result']['remaining_task_processes'] and r['result']['system_rootinfo_unchanged'] for r in receipt['audit'])
   records=[]
   for node,client in enumerate(clients):
    sftp=client.open_sftp()
    try:
     def read(name,limit=2097152):
      with sftp.open('/root/.cache/benchmark-opt-f0e03742/768m7k16p-1/'+run_id+'/'+name,'rb') as stream:data=stream.read(limit+1)
      assert len(data)<=limit;return data
     for rank in range(node*8,node*8+8):
      record=json.loads(read('rank-'+str(rank)+'.started.json',100000));assert record['rank']==rank and record['local_rank']==rank%8 and record['iterations']==20 and record['warmup']==0 and record['accelerator']=='aicpu_ts';records.append(record)
      for suffix in ('stdout','stderr'):(local/('rank-'+str(rank)+'.'+suffix)).write_bytes(read('rank-'+str(rank)+'.'+suffix))
    finally:sftp.close()
   assert sorted(record['rank'] for record in records)==list(range(16));receipt['rank_launches']=records
   text=(local/'rank-0.stdout').read_text(errors='replace');rows=[]
   import re
   for line in text.splitlines():
    if re.match(r'^\s*805224448\s*(?:\||\s)',line):
     columns=[part.strip() for part in line.split('|') if part.strip()]
     if len(columns)>=4:rows.append(columns)
   if len(rows)!=1 or rows[0][-1].lower() not in ('success','pass','ok'):
    receipt.update(status='MEASURED_NEEDS_PARSE',native_execution_complete=True);save(receipt_path,receipt)
    selected=[line[:450] for line in text.splitlines() if re.match(r'^\s*805224448(?:\s|\|)',line) or re.search(r'alg.*bw|bandwidth|\btime\b|\bsize\b|\bcount\b|\bcheck\b',line,re.I)]
    print(json.dumps({'status':'MEASURED_NEEDS_PARSE','mpi_exit':0,'native_execution_complete':True,'result_directory':str(local),'selected_table_lines':selected[-12:],'timing_scope':'stock -t 0; inspect saved AllToAll ACL event timing output','cleanup':receipt['audit']}));return
   latency_us=float(rows[0][1]);native_bandwidth=float(rows[0][2]);assert math.isfinite(latency_us) and latency_us>0 and math.isfinite(native_bandwidth) and native_bandwidth>0
   result={'status':'PASS','operation':'HCCL AICPU AllToAll','accelerator':'aicpu_ts','timing_scope':'stock HCCL AllToAll ACL event interval / 20 operations, -t 0; may include host submission gaps','input_bytes_per_rank':805224448,'bytes_per_peer':50326528,'nonself_bytes_per_rank':754897920,'dtype':'int32','ranks':16,'iterations':20,'warmup':0,'average_device_us':latency_us,'native_algorithm_GBps':native_bandwidth,'effective_per_rank_GBps':754897920/(latency_us*1000),'full_input_algorithm_GBps':805224448/(latency_us*1000),'mpi_exit':0,'correctness_requested':True,'correctness_reported':True,'numeric_result_row':rows[0],'result_directory':str(local),'test_wall_seconds':receipt['test_wall_seconds'],'cleanup':receipt['audit']}
   receipt.update(result,status='PASS');save(receipt_path,receipt);save(campaign/'stage2-hccl-result.json',result)
   with (local/'performance.csv').open('w',newline='',encoding='utf-8') as stream:
    keys=['operation','accelerator','ranks','input_bytes_per_rank','bytes_per_peer','iterations','warmup','average_device_us','native_algorithm_GBps','effective_per_rank_GBps'];writer=csv.DictWriter(stream,fieldnames=keys);writer.writeheader();writer.writerow({key:result[key] for key in keys})
   report=json.dumps(result,ensure_ascii=False);assert len(report.encode())<14000;print(report)
  except Exception as error:
   receipt.update(status='FAIL',error_class=type(error).__name__,error_message=str(error)[:350]);save(receipt_path,receipt);print(json.dumps({'status':'FAIL','result_directory':str(local),'error_class':receipt['error_class'],'error_message':receipt['error_message'],'launch':receipt.get('launch'),'cleanup':receipt.get('cleanup')},ensure_ascii=False));raise SystemExit(1)
  finally:
   for client in clients:client.close()

if __name__=='__main__':main()
