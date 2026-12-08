import contextlib,io,json,os,pathlib,runpy,time
import run_pod94_99 as run
ROOT='/mnt/share/megamoe_ep64_integrated_e261'
REV='25cd25c5044393bae81dcf0d4c4457bfb4b12a88'
run.SHARE_ROOT=ROOT;run.ENV_FILE=ROOT+'/worker_env.sh'
u,entries=run.parse_9499_hosts();h,pw=entries[0]
precision=[]
for bs in (128,512,1024):
 os.environ['COMPARE_BS']=str(bs)
 os.environ.pop('COMPARE_REUSE_BASE_DIR',None)
 if bs==512:os.environ['COMPARE_REUSE_BASE_DIR']=ROOT+'/results/compare-bs512-20261208-110253'
 capture=io.StringIO()
 with contextlib.redirect_stdout(capture):
  runpy.run_path(str(pathlib.Path(__file__).with_name('compare_one_bs.py')),run_name='__main__')
 report=json.loads(capture.getvalue().strip().splitlines()[-1])
 assert report['status']=='PASS' and report['ranks']==64
 precision.append(report)
 print(json.dumps({'phase':'precision','result':report}),flush=True)
# Reuse exact-revision completed comparisons; do not replay successful runs.
for saved in ('compare-bs32-20261208-104850','compare-bs64-20261208-105200','compare-bs256-20261208-103544'):
 code="import json,pathlib; r=json.loads((pathlib.Path("+repr(ROOT+'/results/'+saved)+")/'summary.json').read_text()); assert r['status']=='PASS' and r['candidate_revision']=='"+REV+"' and r['base_revision']=='16cdc6b21273b80d7020d841c647481fedc4e4a0' and r['ranks']==64 and r['bit_mismatches']==0; print(json.dumps(r))"
 rc,out,_=run.ssh_exec(h,u,pw,['python3','-c',code],timeout=25);assert rc==0
 precision.append(json.loads(out))
# The final performance job must not run unless all six precision cases passed.
assert {r['bs'] for r in precision}=={32,64,128,256,512,1024}
deadline=time.monotonic()+120; idle=0
while time.monotonic()<deadline:
 occ=run.check_all_idle(entries,u);idle=idle+1 if not any(occ.values()) else 0
 if idle>=2:break
 time.sleep(5)
assert idle>=2,'NPU busy or indeterminate; performance not launched'
report=run.run_one_job(entries,u,{'variant':'candidate','expected_commit':REV,'timer':0,'bs':[32,64,128,256,512,1024],'combine_policy':'auto','routing':'balanced','run_tag':'candidate-25cd25c-postprecision-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime()),'timeout_s':900,'port':28801,'extra_env':{'HCCL_IF_BASE_PORT':'62532','HCCL_NPU_SOCKET_PORT_RANGE':'auto'}})
assert report.get('status')=='PASS', 'performance job failed: '+json.dumps(report)
rows=report.get('rank_max_percentiles',[])
assert len(rows)==6 and {int(r['tokens_per_rank']) for r in rows}=={32,64,128,256,512,1024}
assert all(int(r['ranks'])==64 and int(r['iterations'])==30 and r['verified_ranks']==64 for r in rows),'incomplete performance samples'
print(json.dumps({'phase':'performance','result':report,'precision_cases_passed':sorted(r['bs'] for r in precision),'default_policy_comparisons':True}),flush=True)
