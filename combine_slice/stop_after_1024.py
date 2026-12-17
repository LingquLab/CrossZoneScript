"""Preserve completed BS1024 measurements and release exact-owned locked scan processes."""
import argparse,contextlib,io,json,sys,time
from pathlib import Path
WAIT=r'''
import json,pathlib,time
base=pathlib.Path('/tmp/combine-slice-e5b6781b-run');deadline=time.monotonic()+110
while True:
 p=base/'combine-slice-e5b6781b-20261217-lock-scan-a2.json';cp=json.loads(p.read_text()) if p.exists() else {}
 if cp.get('state') not in ['NPU_RUNNING_G1_cap1024_scan','ACQUIRING_LOCKS','WAITING_IDLE'] or time.monotonic()>=deadline:break
 time.sleep(2)
print(json.dumps(dict(state=cp.get('state'),results=cp.get('results',[]),workers=cp.get('workers',[]))))
'''
LOCK_AUDIT=r'''
import concurrent.futures,json,subprocess
HOST=r"""
import json,os,pathlib,re,signal,time
root='/dev/shm/combine-slice-e5b6781b-node'+str(NODE)
for owner in pathlib.Path('/tmp').glob('combine-slice-e5b6781b-20261217-lock-scan-a*-node'+str(NODE)+'-lock-owner.json'):
 meta=json.loads(owner.read_text());pid=meta['pid'];run=meta['run_id'];p=pathlib.Path('/proc')/str(pid)
 if not re.fullmatch(r'combine-slice-e5b6781b-20261217-lock-scan-a[1-9][0-9]*',run):continue
 try:
  cmd=(p/'cmdline').read_bytes();start=(p/'stat').read_text().rsplit(')',1)[1].split()[19]
  if not all(s.encode() in cmd for s in [run,root,'/tmp/megamoe-eight-npu.lock','MEGAMOE_LOCK_RUN_ID']):continue
  if (p/'stat').read_text().rsplit(')',1)[1].split()[19]==start:os.kill(pid,signal.SIGTERM)
 except (OSError,IndexError):pass
time.sleep(1)
owned=[]
for owner in pathlib.Path('/tmp').glob('combine-slice-e5b6781b-20261217-lock-scan-a*-node'+str(NODE)+'-lock-owner.json'):
 meta=json.loads(owner.read_text());pid=meta['pid']
 try:
  cmd=(pathlib.Path('/proc')/str(pid)/'cmdline').read_bytes()
  if all(s.encode() in cmd for s in [meta['run_id'],root,'MEGAMOE_LOCK_RUN_ID']):owned.append(pid)
 except OSError:pass
locks=pathlib.Path('/proc/locks').read_text().splitlines()
print(json.dumps(dict(node=NODE,owned_lock_holders_remaining=len(owned),owned_kernel_locks_remaining=sum(any(str(pid)==v for v in line.split()[4:5]) for line in locks for pid in owned),data_preserved=True)))
"""
def one(node):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input='NODE='+str(node)+'\n'+HOST,text=True,capture_output=True,timeout=30)
 assert p.returncode==0,'LOCK_RELEASE_AUDIT_FAILED';return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(nodes=nodes,locks_released=all(n['owned_lock_holders_remaining']==0 and n['owned_kernel_locks_remaining']==0 for n in nodes))))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text());here=Path(__file__).resolve().parent;sys.path.insert(0,str(here));import run
 root=Path.cwd();execution=root/'runs/combine-slice-lock-scan/1/execution'
 assert json.loads((execution/'script-source.json').read_text())['commit']=='54e353199787f25bc31ca090f2aa75952dfe5025'
 deadline=time.monotonic()+35
 while json.loads((execution/'execution.json').read_text())['status'] not in ['EXITED','CANCELLED','TIMED_OUT']:
  assert time.monotonic()<deadline,'DRIVER_NOT_TERMINAL';time.sleep(1)
 final=run.invoke(args,WAIT,130)
 (root/'combine-slice-lock-scan-bs1024-final.json').write_text(json.dumps(final))
 cleanup=(here/'stop_locked.py').read_text().replace('combine-slice-fresh-run/3/','combine-slice-lock-scan/1/').replace('33b2a0f45e1d0c9e58c6866e7ee2c330982b8dee','54e353199787f25bc31ca090f2aa75952dfe5025').replace('fresh-locked-a[1-9][0-9]?','lock-scan-a[1-9][0-9]?').replace('combine-slice-fresh-20261217-lock-switch-stop.json','combine-slice-lock-scan-release.json')
 with contextlib.redirect_stdout(io.StringIO()):exec(compile(cleanup,'stop-owned-scan','exec'),dict(__name__='stop',__file__=str(here/'stop_locked.py')))
 stop=json.loads((root/'combine-slice-lock-scan-release.json').read_text());assert stop['cleanup_confirmed'] and stop['driver_termination_confirmed']
 lock=run.invoke(args,LOCK_AUDIT,50);assert lock['locks_released']
 report=json.loads((root/'combine-slice-fresh-20261217-full.json').read_text())
 for row in final['results']:
  assert row['group']=='G1' and row['bs']==1024 and row['correctness'] and row['bitwise_reference'] and row['max_diff']==0 and row['urma_rows_correct']
  key=row['group']+'/bs'+str(row['bs'])
  if key not in report['completed_keys']:report['results'].append(row);report['completed_keys'].append(key)
 report.update(state='PAUSED_AFTER_BS1024',all_finished_owned_remaining_zero=True)
 (root/'combine-slice-fresh-20261217-full.json').write_text(json.dumps(report))
 result=dict(paused=True,resume_authorized=False,tests_started=False,data_preserved=True,cleanup_confirmed=True,locks_released=True,nodes=stop['nodes'],lock_audit=lock['nodes'],completed_keys=report['completed_keys'],bs1024=[{k:r[k] for k in ['group','bs','p50_us','p95_us','batch_mean_max_rank_us','correctness','max_diff','urma_rows_correct','interference_detected'] if k in r} for r in report['results'] if r['bs']==1024])
 for name in ['combine-slice-paused.json','combine-slice-fresh-20261217-paused.json','combine-slice-lock-scan-release.json']:(root/name).write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))
if __name__=='__main__':main()
