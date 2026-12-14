"""Read saved timer CSVs only; identify late rank/lanes without launching NPU work."""
import argparse,importlib.util,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

CPU=r'''
import csv,json,pathlib
base=pathlib.Path('/dev/shm/pull4-timer1-e5b6781b-20261214-1-node'+str(INDEX))/'pull4_timer1'
results=[]
selected={'KERNEL_TIMING','AIC_END_SYNC','AIV_OUTPUT_SYNC','AIV_FINAL_REDUCE_POLL','AIV_COMBINE_CQE_WAIT','AIV_REDUCE_ISSUE','AIV_COMBINE_URMA_SEND','AIV_SHARED_GMM2_WAIT','AIV_COMBINE_WAIT'}
for rank in range(INDEX*8,INDEX*8+8):
 saved=json.loads((base/f'rank{rank:04d}.json').read_text())
 for summary in saved['cases']:
  bs=summary['bs'];origin=summary['clock_reference'];offset=summary['offset_cycles']
  lanes={};all_rows=[]
  with (base/f'bs{bs}'/f'rank{rank:04d}_timer.csv').open(newline='') as f:
   for row in csv.DictReader(f):
    if row['family'] not in selected:continue
    start=(int(row['start_cycle'])+offset-origin)/1000;end=(int(row['end_cycle'])+offset-origin)/1000
    record={'family':row['family'],'start_us':start,'end_us':end,'duration_us':end-start,'index':int(row['local_index']),'core':int(row['core']),'lane':row['lane']}
    key=(record['core'],record['lane']);lanes.setdefault(key,{}).setdefault(record['family'],[]).append(record);all_rows.append(record)
  top=sorted([x for x in all_rows if x['family']=='KERNEL_TIMING'],key=lambda r:r['end_us'],reverse=True)[:4]
  details=[]
  for kernel in top:
   record=lanes[(kernel['core'],kernel['lane'])]
   late={family:max(events,key=lambda r:r['end_us']) for family,events in record.items()}
   details.append({'core':kernel['core'],'lane':kernel['lane'],'last_events':late})
  families=summary['families']
  results.append({'rank':rank,'bs':bs,'kernel_end_us':families['KERNEL_TIMING']['last_us'],
    'last_reduce_us':families['AIV_REDUCE_ISSUE']['last_us'],'last_cqe_us':families['AIV_COMBINE_CQE_WAIT']['last_us'],
    'last_submit_us':families['AIV_COMBINE_URMA_SEND']['last_us'],'last_shared_fix_observed_us':families['AIV_SHARED_GMM2_WAIT']['last_us'],
    'last_routed_fix_observed_us':families['AIV_COMBINE_WAIT']['last_us'],'reduce_issue_count':families['AIV_REDUCE_ISSUE']['count'],
    'worst_aic_wait':summary['worst_aic_wait'],'late_lanes':details})
print(json.dumps(results,separators=(',',':')))
'''

JUMP=r'''
import concurrent.futures,json,subprocess
def node(i):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+i),'docker exec -i deepep_test python3 -'],input='INDEX='+str(i)+'\n'+CPU,capture_output=True,text=True,timeout=40)
 assert p.returncode==0,'OFFLINE_READ_FAILED_NODE_'+str(i)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=sum(list(pool.map(node,range(8))),[])
assert len(rows)==128
result={'offline_only':True,'new_npu_work':False,'cases':[]}
for bs in [32,64]:
 found=[r for r in rows if r['bs']==bs];assert len(found)==64
 critical=max(found,key=lambda r:r['kernel_end_us'])
 late_reduce=max(found,key=lambda r:r['last_reduce_us'])
 late_cqe=max(found,key=lambda r:r['last_cqe_us'])
 result['cases'].append({'bs':bs,'critical_rank':critical,'latest_reduction_rank':late_reduce,
    'latest_cqe_rank':{'rank':late_cqe['rank'],'last_cqe_us':late_cqe['last_cqe_us'],'kernel_end_us':late_cqe['kernel_end_us']},
    'rank_reduce_issue_count_min':min(r['reduce_issue_count'] for r in found),'rank_reduce_issue_count_max':max(r['reduce_issue_count'] for r in found)})
print(json.dumps(result,separators=(',',':')))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 with tempfile.TemporaryFile() as stream:
  stream.write(('CPU='+repr(CPU)+'\n'+JUMP).encode());stream.seek(0)
  result=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=65))
 (Path.cwd()/'pull4-timer1-offline.json').write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))

if __name__=='__main__':main()
