"""Build and run the 32-QP prefilled control once on server184; preserve failure evidence."""
import argparse
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
from operator_full_run import remote

REMOTE = r'''set -eo pipefail
root=$1
trial=$2
source /usr/local/Ascend/cann-9.3.0/set_env.sh
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:$LD_LIBRARY_PATH"
export TILEXR_UDMA_ROOTINFO_PATH=/root/ubx-ep16-urma-11ef6f3eb3a9/sgl-probe-topology/same_zone_across_4p-rootinfo.json
test -r "$TILEXR_UDMA_ROOTINFO_PATH"
test "$(cat "$root/build-status.txt")" = 'complete 0'
test "$(cat "$root/build-mode")" = dual-test
test ! -e "$root/prefilled-dual13-qp32-$trial"
python3 - <<'NIC'
import json,subprocess
for kind in ('ctx','qp'):
 r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=15)
 assert r.returncode==0,'RDMA occupancy unknown: '+kind
 assert not [x for x in json.loads(r.stdout) if int(x.get('pid',0))>0 and str(x.get('ifname',x.get('dev','hrn5_'))).startswith('hrn5_')],'live RDMA owners: '+kind
NIC
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_prefilled_dual.py" \
 --worker "$root/dispatch-build/ubx_prefilled_dual" --kernel "$root/dispatch-build/ubx_prefilled_dual.o" \
 --fixture /root/ubx-ep16-urma-810350bb2a90/fixtures/ep16/bs512/expert_ids.bin \
 --output "$root/prefilled-dual13-qp32-$trial" --timeout 1800 > "$root/prefilled-dual13-qp32-$trial-run.log" 2>&1
'''
QUERY = r'''import hashlib,json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);label='prefilled-dual13-qp32-'+sys.argv[2];folder=root/label
out={'evidence':str(folder),'summary':None}
summary=folder/'summary.json'
if summary.is_file():
 s=json.loads(summary.read_text());s.pop('ranks',None);out['summary']=s
else:
 out['logs']={}
 for p in [root/(label+'-run.log'),*sorted(folder.glob('rank*.log'))]:
  if not p.is_file():continue
  lines=p.read_text(errors='replace').splitlines();hits=[re.sub(r'[\x00-\x1f\x7f]',' ',v)[-260:] for v in lines if re.search(r'error|fail|timeout|mismatch|invalid',v,re.I)]
  if hits:out['logs'][p.name]=hits[-3:]
 out['round_records']={p.name:len(p.read_text().splitlines()) for p in folder.glob('rank*.jsonl')}
 cells={};bad=[]
 for p in sorted(folder.glob('rank*.jsonl.failure.json')):
  rank=int(re.search(r'rank(\d+)',p.name)[1]);s=json.loads(p.read_text())
  for q in s['queues']:
   if not q['requests']:continue
   key=str(rank//4)+'->'+str(q['peer']//4);cell=cells.setdefault(key,{'active':0,'failed':0});cell['active']+=1;cell['failed']+=bool(q['status'])
   if q['status'] and len(bad)<16:bad.append(dict(rank=rank,round=s['round'],**q))
 out['failure_samples']=bad;out['failure_files_4p_cells']=cells
capacities={}
for p in folder.glob('rank*.log'):
 for sq,cq in re.findall(r'QP rank=\d+ peer=\d+ qpn=\d+ sq=(\d+) cq=(\d+)',p.read_text(errors='replace')):
  key='sq'+sq+'-cq'+cq;capacities[key]=capacities.get(key,0)+1
out['observed_queue_depths']=capacities
mem_arenas=[]
for p in folder.glob('rank*.log'):
 for fields in re.findall(r'MEM arena rank=(\d+) logical=(\d+) owner_offset=(\d+) registration=(\d+) alignment=(\d+) bytes=(\d+) used_bytes=(\d+)',p.read_text(errors='replace')):
  mem_arenas.append(dict(zip(('rank','logical','owner_offset','registration','alignment','bytes','used_bytes'),map(int,fields))))
if mem_arenas:out['mem_arenas']=sorted(mem_arenas,key=lambda v:v['rank'])
if out['summary'] and out['summary'].get('rdma_payload_offset')==0:
 assert {v['rank'] for v in mem_arenas}==set(range(16)) and len(mem_arenas)==16,'missing MEM arena evidence'
 used_bytes=276824064 if out['summary'].get('shared_receive_pool') else 138412032
 assert all(v['registration']==v['logical']+v['owner_offset'] and v['alignment']==2097152 and v['registration']%v['alignment']==0 and v['bytes']==276824064 and v['used_bytes']==used_bytes for v in mem_arenas),'unexpected MEM layout'
dual=[]
for p in folder.glob('rank*.log'):
 for fields in re.findall(r'DUAL registration rank=(\d+) urma_base=(\d+) rdma_base=(\d+) urma_bytes=(\d+) rdma_bytes=(\d+) urma_offset=(\d+) urma_data_bytes=(\d+)',p.read_text(errors='replace')):
  dual.append(dict(zip(('rank','urma_base','rdma_base','urma_bytes','rdma_bytes','urma_offset','urma_data_bytes'),map(int,fields))))
if dual:out['dual_registrations']=sorted(dual,key=lambda v:v['rank'])
if out['summary'] and out['summary'].get('shared_registration'):
 assert len(dual)==16 and {v['rank'] for v in dual}==set(range(16)),'missing shared registration evidence'
 owners={v['rank']:v['registration'] for v in mem_arenas}
 shared_pool=out['summary'].get('shared_receive_pool',False)
 urma_offset,urma_bytes=(0,276824064) if shared_pool else (138412032,54525952)
 assert all(v['urma_base']==v['rdma_base']==owners[v['rank']] and v['urma_bytes']==v['rdma_bytes']==276824064 and v['urma_offset']==urma_offset and v['urma_data_bytes']==urma_bytes for v in dual),'shared registration mismatch'
if out['summary']:assert sum(capacities.values())==512,'missing queue capacity evidence'
out['artifacts']={}
for name in ('ubx_prefilled_dual','ubx_prefilled_dual.o'):
 p=root/'dispatch-build'/name
 if p.is_file():out['artifacts'][name]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
s=json.dumps(out,separators=(',',':'));assert len(s.encode())<22000;print(s)
'''


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 revision=args['revision'];trial=args.get('trial','trial1');host=args['host']
 assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('trial[1-9][0-9]*',trial)
 assert host=='root@90.90.93.184'
 folder=Path(__file__).resolve().parent;run=None
 if not args.get('saved_only',False):
  stage=dict(args,dual_test=True,qualification='',tail_diagnostics=False,sq_diagnostics=False)
  file=Path('dual32-stage.args.json');file.write_text(json.dumps(stage),encoding='utf-8')
  sys.argv=[str(folder/'shared24/observer_stage.py'),'--args-file',str(file)]
  runpy.run_path(str(folder/'shared24/observer_stage.py'),run_name='__main__')
  inventory={'version':1,'defaults':{'user':'root','devices':list(range(16)),'probe_timeout_seconds':30},'environments':[{'name':'dual32','host':host.split('@')[1]}]}
  file=Path('dual32-env-list.json');file.write_text(json.dumps(inventory),encoding='utf-8')
  idle=subprocess.run([sys.executable,str(folder/'npu_status_check.py'),str(file),'--wait-timeout','120','--interval','5'],capture_output=True,timeout=150)
  Path('dual32-idle.green.json').write_bytes(idle.stdout)
  assert idle.returncode==0 and json.loads(idle.stdout)['safe_to_use'],'NPU busy or indeterminate; no workload launched'
  run=remote(host,['bash','-s','--','/root/ubx-ep16-urma-'+revision[:12],trial],REMOTE.encode(),timeout=2100)
  Path('dual32-'+trial+'-run.green.log').write_bytes(run.stdout+run.stderr)
 root='/root/ubx-ep16-urma-'+revision[:12]
 saved=remote(host,['python3','-',root,trial],QUERY.encode(),timeout=120)
 Path('dual32-'+trial+'-saved.green.log').write_bytes(saved.stdout+saved.stderr)
 assert saved.returncode==0,'saved evidence read failed'
 out=json.loads(saved.stdout);out.update(revision=revision,host=host,remote_exit=run.returncode if run else None,saved_only=args.get('saved_only',False))
 if run and run.returncode:out['launch_tail']=(run.stdout+run.stderr).decode(errors='replace')[-800:]
 value=json.dumps(out,separators=(',',':'));assert len(value.encode())<24000
 Path('dual32-'+revision[:12]+'-'+trial+'.green.json').write_text(value,encoding='utf-8');print(value)
 raise SystemExit(0 if args.get('saved_only') or (run.returncode==0 and out['summary']) else 10)

if __name__=='__main__':main()
