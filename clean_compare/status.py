"""Read progress, measured rows and exact-owned lock/process state; never start or stop work."""
import argparse,json,sys
from pathlib import Path

HOST=r'''
import collections,json,pathlib,re
root=pathlib.Path('/dev/shm/small-bs-clean-e5b6781b-node'+str(NODE))
owned=[]
for proc in pathlib.Path('/proc').glob('[0-9]*/environ'):
 try:env=proc.read_bytes().split(b'\0')
 except OSError:continue
 if ('MEGAMOE_TEST_ROOT='+str(root)).encode() in env:owned.append(int(proc.parent.name))
lock_pids=[]
for path in pathlib.Path('/tmp').glob('small-bs-clean-e5b6781b-20261218-*-node'+str(NODE)+'-lock-owner.json'):
 meta=json.loads(path.read_text());tag=meta.get('run_id','')
 if not re.fullmatch(r'small-bs-clean-e5b6781b-20261218-(?:resume1-)?a[1-9][0-9]*',tag):continue
 try:cmd=(pathlib.Path('/proc')/str(meta['pid'])/'cmdline').read_bytes()
 except OSError:continue
 if all(s.encode() in cmd for s in [tag,str(root),'/tmp/megamoe-eight-npu.lock','MEGAMOE_LOCK_RUN_ID']):lock_pids.append(meta['pid'])
lines=pathlib.Path('/proc/locks').read_text().splitlines()
row=dict(node=NODE,owned_remaining=len(owned),owned_lock_holders_remaining=len(lock_pids),owned_kernel_locks_remaining=sum(any(str(pid)==field for field in line.split()[4:5]) for line in lines for pid in lock_pids))
base=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
records=[json.loads(p.read_text()) for p in base.glob('rank*.json')]
row.update(rank_records=len(records),stages=dict(collections.Counter(r.get('stage','unknown') for r in records)),complete_ranks=sum(bool(r.get('complete')) for r in records),completed_keys=sorted({(c['group'],c['bs']) for r in records for c in r.get('cases',[])}))
print(json.dumps(row))
'''
REMOTE=r'''
import concurrent.futures,json,pathlib,subprocess,time
base=pathlib.Path('/tmp/small-bs-clean-e5b6781b-run')
p=base/(RUN+'.json');cp=json.loads(p.read_text()) if p.exists() else {}
p=base/(RUN+'-controller.json');controller=json.loads(p.read_text()) if p.exists() else {}
def one(node):
 code='NODE='+str(node)+'\nRUN='+repr(RUN)+'\nLABEL='+repr(LABEL)+'\n'+HOST
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=30)
 return json.loads(p.stdout) if p.returncode==0 else dict(node=node,query_failed=True,owned_remaining=None)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
locks=cp.get('lock_acquisition',[])
print(json.dumps(dict(checked_at_epoch=time.time(),checkpoint={k:cp.get(k) for k in ['state','started_npu','idle_wait_seconds','npu_window_seconds']},controller=controller,results_available=len(cp.get('results',[])),all_8_locks_were_acquired=len(locks)==8 and all(n.get('lock_ready') for n in locks),nodes=nodes,owned_resources_released=len(nodes)==8 and all(n.get('owned_remaining')==0 and n.get('owned_lock_holders_remaining')==0 and n.get('owned_kernel_locks_remaining')==0 for n in nodes))))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
 root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here.parent/'mega_env'));sys.path.insert(0,str(here));import run
 execution=root/'runs/small-bs-clean-resume1/1/execution'
 assert json.loads((execution/'script-source.json').read_text())['commit']=='38ac90d815f54fe3b43853c96168a081c312d2f8'
 result=dict(read_only=True,new_npu_work=False,npu_queries_run=False)
 active=root/'small-bs-clean-20261218-resume1-audit/active.json'
 if active.exists():
  current=json.loads(active.read_text());result['active']=current
  label=current['job']['id']+'_a'+str(current['attempt'])
  result['remote']=run.invoke(args,'RUN='+repr(current['run_id'])+'\nLABEL='+repr(label)+'\nHOST='+repr(HOST)+'\n'+REMOTE,55)
 report=json.loads((root/'small-bs-clean-20261218-full.json').read_text())
 result.update(driver=json.loads((execution/'execution.json').read_text()),state=report['state'],completed_keys=report['completed_keys'],failed_jobs=report.get('failed_jobs',[]),pending_jobs=[j['id'] for j in report.get('pending_jobs',[])],last_attempts=report.get('attempts',[])[-5:],all_finished_owned_remaining_zero=report.get('all_finished_owned_remaining_zero'))
 keep=['group','bs','p50_us','p95_us','batch_mean_max_rank_us','correctness','bitwise_reference','max_diff','urma_rows_correct','interference_detected','source_run_id']
 result['results']=[{k:r[k] for k in keep if k in r} for r in report['results']]
 if result['driver'].get('exit_code') not in [0,None]:
  p=execution/'stderr.log';result['error_types']=[s[:450] for s in p.read_text(errors='replace').splitlines() if s.startswith(('AssertionError','FileNotFoundError','RuntimeError','ImportError'))][-3:] if p.exists() else []
 encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<16000
 (root/'small-bs-clean-20261218-status.json').write_text(encoded);print(encoded)
if __name__=='__main__':main()
