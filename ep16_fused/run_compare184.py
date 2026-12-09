import json,pathlib,subprocess
from transport import find_ssh
REMOTE=r'''
import hashlib,json,pathlib,subprocess,shlex,time,os,signal,re,statistics
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1');cfg=json.loads((root/'prepare-receipt.json').read_text());assert cfg['status']=='PREPARED'
old=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')
receipt=root/'comparison-receipt.json';assert not receipt.exists(),'Inspect prior comparison before rerunning'
state={'status':'RUNNING','cases':[],'capacity':512,'batches':[128,256,512],'gid_index':1,'test_script_sha256':cfg['test_script_sha256']}
def save():receipt.write_text(json.dumps(state,indent=2))
def idle():
 p=subprocess.run(['python3',str(old/'check_npu_status.py'),str(old/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=150)
 assert p.returncode==0,'Device occupancy not idle: '+p.stdout[-1200:]
def clean(text):return re.sub(r'[\x00-\x08\x0b-\x1f]','',text)
changed=[];save()
try:
 assert hashlib.sha256(pathlib.Path(cfg['test_script']).read_bytes()).hexdigest()==cfg['test_script_sha256']
 idle()
 assert pathlib.Path('/sys/class/net/enP1s107f0/address').read_text().strip()=='94:0e:e7:1f:da:e2'
 for iface in ['ens100f0','ens101f0','ens102f0','ens103f0','enP1s104f0','enP1s105f0','enP1s106f0']:
  q=subprocess.run(['ip','-j','neigh','show','to','30.30.30.124','dev',iface],capture_output=True,text=True,check=True);prior=json.loads(q.stdout)
  if prior and any(x.get('state')!=['FAILED'] for x in prior):
   assert all(x.get('lladdr')=='94:0e:e7:1f:da:e2' for x in prior);continue
  subprocess.run(['ip','neigh','replace','30.30.30.124','lladdr','94:0e:e7:1f:da:e2','nud','permanent','dev',iface],capture_output=True,check=True);changed.append(iface)
 for batch in [128,256,512]:
  for variant in ['baseline','candidate']:
   idle();name=f'{variant}-bs{batch}-m512-v1';d=root/name;d.mkdir();row={'variant':variant,'batch':batch,'revision':cfg[variant+'_revision'],'status':'RUNNING','root':str(d),'started':time.time()};state['cases'].append(row);save()
   args=json.loads((old/'test-command-attempt9.json').read_text())['argv']
   args=list(args);args[0]=cfg[variant+'_python'];args[2]=cfg['test_script']
   for key,value in {'--num-tokens':str(batch),'--num-max-tokens-per-rank':'512','--output-dir':str(d/'output'),'--run-name':name,'--clock-align-lead-us':'10000000','--clock-align-interval-us':'1000'}.items():args[args.index(key)+1]=value
   exports=dict(json.loads((old/'test-command-attempt9.json').read_text())['exports'])
   exports.update(DEEPEP_UBX_RDMA_GID_INDEX='1',DEEPEP_LL_RUN_REVISION=cfg[variant+'_revision'],DEEPEP_LL_RUN_DIRTY='0',EP_JIT_CACHE_DIR=str(root/(variant+'-jit-cache')),OUTPUT_DIR=str(d/'output'),ASCEND_HOME_PATH=cfg['cann'],SHMEM_ROOT=cfg['sdk'],TORCH_DEVICE_BACKEND_AUTOLOAD='0',SHMEM_LOG_PATH=str(d/'shmem-logs'))
   (d/'shmem-logs').mkdir()
   prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nunset PYTHONPATH RANK WORLD_SIZE LOCAL_RANK DEEPEP_LL_INIT_TRACE\nulimit -Sn 65536\n'
   for key,value in exports.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
   (d/'command.json').write_text(json.dumps({'argv':args,'exports':exports},indent=2))
   with (d/'stdout.log').open('w') as out,(d/'stderr.log').open('w') as err:
    p=subprocess.Popen(['bash','--noprofile','--norc','-c',prefix+shlex.join(args)],stdout=out,stderr=err,cwd=d,start_new_session=True);row['pid']=p.pid;save()
    try:rc=p.wait(timeout=900)
    except subprocess.TimeoutExpired:
     os.killpg(p.pid,signal.SIGTERM)
     try:p.wait(timeout=30)
     except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
     rc=124
   row.update(exit_code=rc,elapsed_seconds=time.time()-row['started']);save();idle()
   try:
    assert rc==0,'Test process failed'
    report=json.loads((d/'output'/name/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and report['result_count']==1
    result=report['results'][0];assert result['correctness']=='passed'
    acceptance=result['clock_alignment']['acceptance'];assert acceptance['records_complete'] and acceptance['all_cores_waited'] and acceptance['no_early_release'] and acceptance['count_outputs_checked']==100
    perf=result['dispatch'];ranks=perf['ranks'];assert len(ranks)==16 and all(len(x['kernel_us'])==100 for x in ranks)
    slow=[max(x['kernel_us'][i] for x in ranks) for i in range(50,100)]
    row.update(status='PASS',correctness='passed',clock_acceptance=acceptance,performance={k:perf[k] for k in ['mean_kernel_us','p50_kernel_us','p99_kernel_us','min_rank_mean_kernel_us','max_rank_mean_kernel_us']},slowest_rank_mean_us=statistics.mean(slow),summary_file=str(d/'output'/name/'summary.json'))
   except Exception as e:
    row.update(status='FAIL',error=str(e),stderr_tail=clean((d/'stderr.log').read_text(errors='replace'))[-2500:])
   save()
 state['status']='PASS' if all(x['status']=='PASS' for x in state['cases']) else 'FAIL'
except Exception as e:state.update(status='FAIL',error=str(e)[:1600])
finally:
 errors=[]
 for iface in changed:
  p=subprocess.run(['ip','neigh','del','30.30.30.124','dev',iface],capture_output=True)
  if p.returncode:errors.append(iface)
 state['temporary_neighbor_cleanup']={'removed':changed,'errors':errors}
 if errors:state['status']='FAIL'
 save()
print(json.dumps(state,separators=(',',':')))
raise SystemExit(0 if state['status']=='PASS' else 1)
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=6900)
pathlib.Path('comparison.stdout.log').write_text(p.stdout,encoding='utf-8');pathlib.Path('comparison.stderr.log').write_text(p.stderr,encoding='utf-8')
if p.returncode:
 try:d=json.loads(p.stdout);brief={'status':d['status'],'error':d.get('error'),'cases':[{k:v for k,v in x.items() if k in ['variant','batch','status','error','exit_code']} for x in d['cases']]}
 except ValueError:brief={'stderr':p.stderr[-1600:]}
 raise RuntimeError('Comparison incomplete: '+json.dumps(brief,separators=(',',':'))[:2800])
print(p.stdout.strip())
