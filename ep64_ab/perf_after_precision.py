import datetime,json,pathlib,time
import run_pod94_99 as run
ROOT='/mnt/share/megamoe_ep64_integrated_e261';REV='25cd25c5044393bae81dcf0d4c4457bfb4b12a88'
run.SHARE_ROOT=ROOT;run.ENV_FILE=ROOT+'/worker_env.sh'
u,entries=run.parse_9499_hosts();h,pw=entries[0]
saved=['compare-bs32-20261208-104850','compare-bs64-20261208-105200','compare-bs128-20261208-110916','compare-bs256-20261208-103544','compare-bs512-20261208-110253','compare-bs1024-20261208-111210']
code='''import pathlib,json
rows=[json.loads((pathlib.Path(ROOT)/'results'/name/'summary.json').read_text()) for name in SAVED]
assert {r['bs'] for r in rows}=={32,64,128,256,512,1024}
assert all(r['status']=='PASS' and r['candidate_revision']==REV and r['base_revision']=='16cdc6b21273b80d7020d841c647481fedc4e4a0' and r['ranks']==64 and r['compared_seed_rank_pairs']==128 and not r.get('base_policy_override') and r['global_diff_max']<5e-6 and r['max_token_diff']<5e-6 and r['routing_counts_checked'] and r['repeat_consistency_checked'] for r in rows)
print(json.dumps({'default_precision_bs_passed':sorted(r['bs'] for r in rows)}))
'''
code='ROOT='+repr(ROOT)+'\nSAVED='+repr(saved)+'\nREV='+repr(REV)+'\n'+code
rc,out,_=run.ssh_exec(h,u,pw,['python3','-c',code],timeout=30);assert rc==0
print(out.strip(),flush=True)
state=pathlib.Path.cwd()/'performance-wait.json'
deadline=time.monotonic()+7200;idle=0;checks=0
while time.monotonic()<deadline:
 checks+=1
 occ=run.check_all_idle(entries,u);idle=idle+1 if not any(occ.values()) else 0
 report={'phase':'WAITING_FOR_IDLE','checked_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'checks':checks,'consecutive_idle_checks':idle,'occupancy':occ,'performance_started':False}
 state.write_text(json.dumps(report),encoding='utf-8')
 if idle>=2:break
 time.sleep(5)
assert idle>=2,'idle monitor expired; performance not launched'
report=run.run_one_job(entries,u,{'variant':'candidate','expected_commit':REV,'timer':0,'bs':[32,64,128,256,512,1024],'combine_policy':'auto','routing':'balanced','run_tag':'candidate-25cd25c-final-perf-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime()),'timeout_s':900,'port':28851,'extra_env':{'HCCL_IF_BASE_PORT':'64532','HCCL_NPU_SOCKET_PORT_RANGE':'auto'}})
assert report.get('status')=='PASS','performance job failed: '+json.dumps(report)
rows=report.get('rank_max_percentiles',[])
assert len(rows)==6 and {int(r['tokens_per_rank']) for r in rows}=={32,64,128,256,512,1024}
assert all(int(r['ranks'])==64 and int(r['iterations'])==30 and r['verified_ranks']==64 for r in rows),'incomplete performance samples'
report['default_precision_bs_passed']=[32,64,128,256,512,1024]
with run.ssh_connect_host(h,u,pw) as client:
 with client.open_sftp() as sftp:
  with sftp.open(report['output_dir']+'/summary.json','w') as f:f.write(json.dumps(report))
state.write_text(json.dumps({'phase':'PERFORMANCE_COMPLETE','output_dir':report['output_dir']}),encoding='utf-8')
print(json.dumps(report),flush=True)
