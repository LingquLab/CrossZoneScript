import json
import pathlib
import shlex
import subprocess

STAGE = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
REMOTE = r'''
import decimal,hashlib,json,pathlib,statistics,sys
ROOT=pathlib.Path('/root/ubx79-peer4-d975746-stbQBvrU')
REVISION='d97574606f4d99eb9f34d1c123bc7ce2a533f9de'
sys.path.insert(0,str(ROOT/'source/dispatch/dispatch-release/tests/hardware'))
from clock_results import correct

def stats(values):
 return dict(min=min(values),mean=statistics.mean(values),median=statistics.median(values),max=max(values))

def transfer_window(row):
 # 每个核恰有一个独占 Jetty，以门铃发起至本核观察到尾 CQE 的打点为端点。
 assert len(row['cores'])==len(row['doorbells']) and row['cores']
 assert all(begin<bell<end for (begin,end),bell in zip(row['cores'],row['doorbells']))
 return min(row['doorbells']),max(end for begin,end in row['cores'])

assert transfer_window({'cores':[[1,140],[2,150]],'doorbells':[100,110]})==(100,150)
assert 200000/(50*1000)==4
matrix=ROOT/'four-jetty-each32-matrix'
results=[]
for path,devices in [('within_4p',[0,1,2,3]),('same_zone_across_4p',[0,4,8,12])]:
 case=matrix/path/'wqe16'/'tokens128'
 saved=json.loads((case/'result.json').read_text())
 assert saved['revision']==REVISION and saved['payload_verified'] and saved['worker_exit_checked']
 assert (saved['tokens_per_peer'],saved['tokens_per_wqe'],saved['forwarders_per_rank'],saved['warmup'],saved['measured'])==(128,16,12,10,50)
 directory=pathlib.Path(saved['directory'])
 rows=[]; models=[]; rank_results=[]; raw_hashes={}
 byte_count=128*4096*3
 for rank,device in enumerate(devices):
  timing=directory/('rank'+str(rank)+'.timings.jsonl')
  model_path=directory/('rank'+str(rank)+'.timings.jsonl.clock.json')
  samples=[json.loads(line) for line in timing.read_text().splitlines()]
  model=json.loads(model_path.read_text())
  assert len(samples)==60 and [row['round'] for row in samples]==list(range(60))
  assert all(len(row['cores'])==12 and len(row['doorbells'])==12 and row['tokens_per_wqe']==16 and row['token_bytes']==4096 for row in samples)
  assert model['state']==2 and model['rank']==rank and model['frequency']==1000000000
  assert 1+model['rate']>0
  windows=[transfer_window(row) for row in samples]
  durations=[(end-start)/1000 for start,end in windows[10:]]
  assert all(end-start<=row['drain_end']-row['issue_begin'] for (start,end),row in zip(windows,samples))
  rank_results.append({'rank':rank,'device':device,'bytes_per_round':byte_count,'doorbell_to_poll_us':stats(durations),'send_GBps':stats([byte_count/(duration*1000) for duration in durations])})
  rows.append(samples); models.append(model)
  raw_hashes[timing.name]=hashlib.sha256(timing.read_bytes()).hexdigest()
  raw_hashes[model_path.name]=hashlib.sha256(model_path.read_bytes()).hexdigest()
 system_durations=[]
 with decimal.localcontext() as context:
  context.prec=40
  for round_id in range(10,60):
   assert len({samples[round_id]['clock_target'] for samples in rows})==1
   windows=[transfer_window(samples[round_id]) for samples in rows]
   starts=[correct(model,decimal.Decimal(window[0])) for model,window in zip(models,windows)]
   ends=[correct(model,decimal.Decimal(window[1])) for model,window in zip(models,windows)]
   system_durations.append(float(max(ends)-min(starts))/1000)
 result={'revision':REVISION,'path':path,'metric':'doorbell_to_tail_cqe_poll','rank_window':'earliest doorbell through latest per-core tail CQE observation','system_window':'calibrated earliest doorbell through latest tail CQE observation across ranks','warmup':10,'measured':50,'bytes_per_rank':byte_count,'total_send_bytes':byte_count*4,'tokens_per_peer':128,'tokens_per_jetty':32,'tokens_per_wqe':16,'jettys_per_rank':12,'cores_per_rank':12,'system_duration_us':stats(system_durations),'system_send_GBps':stats([byte_count*4/(duration*1000) for duration in system_durations]),'per_rank':rank_results,'rank_mean_average_GBps':statistics.mean(rank['send_GBps']['mean'] for rank in rank_results),'payload_verified':True,'worker_exit_checked':True,'raw_file_sha256':raw_hashes,'original_issue_to_poll_system_GBps':saved['system_send_GBps']}
 (case/'doorbell-poll-result.json').write_text(json.dumps(result,indent=2))
 (directory/'doorbell-poll-summary.json').write_text(json.dumps(result,indent=2))
 results.append(result)
(matrix/'doorbell-poll-results.json').write_text(json.dumps(results,indent=2))
print(json.dumps({'recomputed_from_existing_samples':True,'metric':'doorbell_to_tail_cqe_poll','cases':[{key:value for key,value in result.items() if key!='raw_file_sha256'} for result in results]}))
'''


def main():
    source=STAGE/'recompute_doorbell_poll.py'
    source.write_text(REMOTE,encoding='utf-8')
    remote='/root/ubx79-peer4-d975746-stbQBvrU'
    upload=subprocess.run(['scp','-q','-o','BatchMode=yes',str(source),'root@90.90.93.79:'+remote+'/'],capture_output=True,text=True,timeout=30)
    assert upload.returncode==0,upload.stderr[-1200:]
    result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.79','python3 '+shlex.quote(remote+'/recompute_doorbell_poll.py')],capture_output=True,text=True,timeout=45)
    (STAGE/'doorbell-poll-recompute-output.log').write_text(result.stdout+result.stderr,encoding='utf-8')
    assert len(result.stdout.encode())<14000
    print(result.stdout,end='')
    if result.returncode: raise RuntimeError(result.stderr[-1800:])


if __name__=='__main__': main()
