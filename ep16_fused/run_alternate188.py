"""Run one isolated no-profiler BS512 case after explicit host188 handoff."""
import json,shlex,subprocess
from transport import find_ssh
q=subprocess.run([*find_ssh('90.90.93.184'),'cat /root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1/test-command-attempt9.json'],capture_output=True,text=True,timeout=30)
assert q.returncode==0,'Read reference command failed'
command=json.loads(q.stdout)
REMOTE=r'''
import concurrent.futures,hashlib,ipaddress,json,os,pathlib,shlex,signal,subprocess,time
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2');cfg=json.loads((root/'prepare-receipt.json').read_text());assert cfg['status']=='PREPARED'
d=root/'bs512-noprof-v1';assert not d.exists(),'Inspect existing test receipt before retry';d.mkdir();receipt=d/'receipt.json'
s={'status':'RUNNING','host':'90.90.93.188','batch':512,'capacity':512,'profiling_enabled':False,'revision':cfg['revision'],'phase':'occupancy','started':time.time()};changed=[]
def save():receipt.write_text(json.dumps(s,indent=2))
def query(i):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=15)
 return p.returncode==0 and 'No process in device' in p.stdout
def idle():
 with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:return all(pool.map(query,range(16)))
save()
try:
 assert idle(),'16 NPUs not idle; no test launched'
 assert hashlib.sha256(pathlib.Path(cfg['test_script']).read_bytes()).hexdigest()=='2e52ee10716210e06c5ce8ddb1ace4ebabd50db0c93e3402fb1bf409b9995560'
 interface='enP1s107f0';mac=pathlib.Path('/sys/class/net/'+interface+'/address').read_text().strip()
 gid=pathlib.Path('/sys/class/infiniband/hrn5_7/ports/1/gids/1').read_text().strip();ip=str(ipaddress.IPv6Address(gid).ipv4_mapped);assert ip!='None'
 for iface in ('ens100f0','ens101f0','ens102f0','ens103f0','enP1s104f0','enP1s105f0','enP1s106f0'):
  q=subprocess.run(['ip','-j','neigh','show','to',ip,'dev',iface],capture_output=True,text=True,check=True);prior=json.loads(q.stdout)
  if prior and any(x.get('state')!=['FAILED'] for x in prior):
   assert all(x.get('lladdr')==mac for x in prior),'Existing neighbor differs';continue
  subprocess.run(['ip','neigh','replace',ip,'lladdr',mac,'nud','permanent','dev',iface],capture_output=True,check=True);changed.append(iface)
 name='candidate-bs512-m512-host188-noprof-v1';args=list(command['argv']);args[0]=cfg['python'];args[2]=cfg['test_script']
 args.append('--skip-perf-test')
 for key,val in {'--num-tokens':'512','--num-max-tokens-per-rank':'512','--output-dir':str(d/'output'),'--run-name':name,'--master-port':'27932','--shmem-port':'27933','--clock-align-lead-us':'10000000','--clock-align-interval-us':'1000'}.items():args[args.index(key)+1]=val
 exports=dict(command['exports']);exports.update(MASTER_PORT='27932',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:27933',DEEPEP_UBX_RDMA_GID_INDEX='1',DEEPEP_LL_RUN_REVISION=cfg['revision'],DEEPEP_LL_RUN_DIRTY='1',EP_JIT_CACHE_DIR=str(d/'jit-cache'),OUTPUT_DIR=str(d/'output'),SHMEM_LOG_PATH=str(d/'shmem-logs'),ASCEND_HOME_PATH=cfg['cann'],SHMEM_ROOT=cfg['sdk'],TORCH_DEVICE_BACKEND_AUTOLOAD='0')
 (d/'shmem-logs').mkdir();prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nunset PYTHONPATH RANK WORLD_SIZE LOCAL_RANK\nulimit -Sn 65536\n'
 for k,v in exports.items():prefix+='export '+k+'='+shlex.quote(v)+'\n'
 prefix+='export LD_LIBRARY_PATH='+shlex.quote(':'.join(cfg['library_paths']))+':${LD_LIBRARY_PATH:-}\n'
 (d/'command.json').write_text(json.dumps({'argv':args,'exports':exports},indent=2));s['phase']='bs512';save()
 with (d/'stdout.log').open('w') as out,(d/'stderr.log').open('w') as err:
  p=subprocess.Popen(['bash','--noprofile','--norc','-c',prefix+shlex.join(args)],cwd=d,stdout=out,stderr=err,start_new_session=True);s['pid']=p.pid;save()
  try:rc=p.wait(timeout=900)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=30)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 s.update(exit_code=rc,elapsed_seconds=round(time.time()-s['started'],2));save()
 assert rc==0,'Test failed: '+(d/'stderr.log').read_text(errors='replace')[-1400:]
 report=json.loads((d/'output'/name/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and report['result_count']==1
 result=report['results'][0];assert result['correctness']=='passed';a=result['clock_alignment']['acceptance'];assert all(a[k] for k in ('records_complete','all_cores_waited','no_early_release')) and a['count_outputs_checked']==100
 s.update(status='PASS',correctness='passed',acceptance=a)
except Exception as e:s.update(status='FAIL',error=str(e)[:1600])
finally:
 failures=[]
 for iface in changed:
  q=subprocess.run(['ip','neigh','del',ip,'dev',iface],capture_output=True)
  if q.returncode:failures.append(iface)
 s.update(phase='finished',posttest_idle=idle(),neighbor_cleanup={'removed':changed,'failures':failures});save()
print(json.dumps(s,separators=(',',':')))
'''
code='command='+repr(command)+'\n'+REMOTE
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=code,capture_output=True,text=True,timeout=1020)
if p.returncode:raise RuntimeError(p.stderr[-700:])
print(p.stdout.strip())
