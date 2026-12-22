import json
import pathlib
import shlex
import subprocess

STAGE = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
REMOTE = r'''
import collections,csv,decimal,hashlib,json,pathlib,statistics
BASE=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')
DEST=BASE/'doorbell-poll-all-configurations'
DEVICES={'within_4p':[0,1,2,3],'same_zone_across_4p':[0,4,8,12]}
BATCHES=[
 {'id':'baseline','revision':'74a12b68dd199f8116328608b641586f61231299','root':BASE/'test-20261222T155644','manifest':True,'tokens':[8,16,32],'groups':[1],'targets':[3,3,2]},
 {'id':'eight_core','revision':'ecdad99f4fffca5a5f9768292295b9337a10af3f','root':pathlib.Path('/root/ubx79-wqe-ecdad99-UwOjwSxC/wqe-grouping-matrix'),'tokens':[8,16,32],'groups':[1,4,8,16],'targets':[3,3,2]},
 {'id':'one_jetty','revision':'f37e41f4eff5984b8aab32751eafc53eecaac759','root':pathlib.Path('/root/ubx79-peer1-f37e41f-bu6yStFn/one-jetty-matrix'),'tokens':[8,16,32],'groups':[8,16],'targets':[1,1,1]},
 {'id':'two_jetty','revision':'064771120f65ab1a424faf9989f6d60c42d0b64e','root':pathlib.Path('/root/ubx79-peer2-0647711-ke4i0KCe/two-jetty-matrix'),'tokens':[8,16,32],'groups':[8,16],'targets':[2,2,2]},
 {'id':'two_jetty_each32','revision':'064771120f65ab1a424faf9989f6d60c42d0b64e','root':pathlib.Path('/root/ubx79-peer2-0647711-ke4i0KCe/two-jetty-each32-matrix'),'tokens':[64],'groups':[16],'targets':[2,2,2]},
 {'id':'four_jetty_each32','revision':'d97574606f4d99eb9f34d1c123bc7ce2a533f9de','root':pathlib.Path('/root/ubx79-peer4-d975746-stbQBvrU/four-jetty-each32-matrix'),'tokens':[128],'groups':[16],'targets':[4,4,4]}]

def stats(values):
 return dict(min=min(values),mean=statistics.mean(values),median=statistics.median(values),max=max(values))

def corrected(model,cycle):
 return decimal.Decimal(cycle)+decimal.Decimal(str(model['offset']))+decimal.Decimal(str(model['rate']))*(decimal.Decimal(cycle)-decimal.Decimal(model['anchor']))

def transfer_window(row):
 assert row['cores'] and len(row['cores'])==len(row['doorbells'])
 assert all(begin<bell<end for (begin,end),bell in zip(row['cores'],row['doorbells']))
 assert row['issue_begin']==min(begin for begin,end in row['cores'])
 assert row['drain_end']==max(end for begin,end in row['cores'])
 return min(row['doorbells']),row['drain_end']

def wqe_layout(tokens,targets,group):
 counts=[]
 for workers in targets:
  for lane in range(workers):
   core_tokens=(lane+1)*tokens//workers-lane*tokens//workers
   counts.append([min(group,core_tokens-offset) for offset in range(0,core_tokens,group)])
 assert sum(map(sum,counts))==tokens*3
 return counts

def recompute(batch,saved,source_path,case_path):
 assert saved['revision']==batch['revision'] and saved['payload_verified'] and saved['worker_exit_checked']
 path=saved['path']; tokens=saved['tokens_per_peer']; group=saved.get('tokens_per_wqe',1)
 assert path in DEVICES and tokens in batch['tokens'] and group in batch['groups']
 directory=pathlib.Path(saved['directory']); summary_path=directory/'summary.json'
 summary=json.loads(summary_path.read_text())
 assert summary['passed'] and summary['backend']=='urma'
 assert (summary['warmup'],summary['measured'],summary['token_bytes'])==(10,50,4096)
 assert summary.get('tokens_per_wqe',1)==group and summary['tokens_per_peer']==tokens
 cores=sum(batch['targets']); allocated=3*max(batch['targets']); byte_count=tokens*4096*3
 assert summary['forwarders_per_rank']==cores and summary['bytes_per_rank']==byte_count
 assert summary['total_bytes_per_round']==byte_count*4
 assert summary['active_qps_per_target']==batch['targets'] and summary['allocated_qps_per_rank']==allocated
 layout=wqe_layout(tokens,batch['targets'],group)
 if 'wqe_token_counts_per_core' in summary: assert summary['wqe_token_counts_per_core']==layout
 histogram=dict(collections.Counter(count for core in layout for count in core))
 rows=[]; models=[]; windows_by_rank=[]; rank_results=[]
 raw_hashes={str(source_path):hashlib.sha256(source_path.read_bytes()).hexdigest(),str(summary_path):hashlib.sha256(summary_path.read_bytes()).hexdigest()}
 for rank,device in enumerate(DEVICES[path]):
  timing=directory/('rank'+str(rank)+'.timings.jsonl'); model_path=directory/('rank'+str(rank)+'.timings.jsonl.clock.json')
  samples=[json.loads(line) for line in timing.read_text().splitlines()]; model=json.loads(model_path.read_text())
  assert len(samples)==60 and [row['round'] for row in samples]==list(range(60))
  assert all(len(row['cores'])==cores and row.get('token_bytes',4096)==4096 and row.get('tokens_per_wqe',1)==group for row in samples)
  assert (model['state'],model['rank'],model['frequency'])==(2,rank,1000000000) and decimal.Decimal(str(model['rate']))>-1
  windows=[transfer_window(row) for row in samples]
  durations=[(end-start)/1000 for start,end in windows[10:]]
  assert all(0<end-start<=row['drain_end']-row['issue_begin'] for (start,end),row in zip(windows,samples))
  rank_results.append(dict(rank=rank,device=device,bytes_per_round=byte_count,doorbell_to_poll_us=stats(durations),send_GBps=stats([byte_count/(duration*1000) for duration in durations])))
  rows.append(samples); models.append(model); windows_by_rank.append(windows)
  raw_hashes[str(timing)]=hashlib.sha256(timing.read_bytes()).hexdigest(); raw_hashes[str(model_path)]=hashlib.sha256(model_path.read_bytes()).hexdigest()
 system_durations=[]
 with decimal.localcontext() as context:
  context.prec=40
  for r in range(10,60):
   assert len({samples[r]['clock_target'] for samples in rows})==1
   starts=[corrected(model,windows[r][0]) for model,windows in zip(models,windows_by_rank)]
   ends=[corrected(model,windows[r][1]) for model,windows in zip(models,windows_by_rank)]
   system_durations.append(float(max(ends)-min(starts))/1000)
 result=dict(batch=batch['id'],revision=batch['revision'],path=path,tokens_per_peer=tokens,tokens_per_wqe=group,token_bytes=4096,warmup=10,measured=50,cores_per_rank=cores,jettys_created_per_rank=allocated,jettys_active_per_rank=cores,active_jettys_per_target=batch['targets'],wqes_per_rank=sum(map(len,layout)),wqe_token_histogram_per_rank=histogram,bytes_per_rank=byte_count,total_send_bytes=byte_count*4,metric='doorbell_to_tail_cqe_poll',rank_window='earliest doorbell through latest per-core tail CQE observation',system_window='calibrated earliest doorbell through latest tail CQE observation across four ranks',system_send_GBps=stats([byte_count*4/(duration*1000) for duration in system_durations]),system_duration_us=stats(system_durations),per_rank=rank_results,rank_mean_average_GBps=statistics.mean(v['send_GBps']['mean'] for v in rank_results),payload_verified=True,worker_exit_checked=True,directory=str(directory),raw_file_sha256=raw_hashes,original_issue_to_poll_system_GBps=saved['system_send_GBps'])
 (directory/'doorbell-poll-summary.json').write_text(json.dumps(result,indent=2))
 (case_path/'doorbell-poll-result.json').write_text(json.dumps(result,indent=2))
 return result

assert transfer_window({'cores':[[1,140],[2,150]],'doorbells':[100,110],'issue_begin':1,'drain_end':150})==(100,150)
assert sum(map(len,wqe_layout(128,[4,4,4],16)))==24
assert sum(map(len,wqe_layout(32,[3,3,2],16)))==8
assert wqe_layout(64,[2,2,2],16)==[[16,16]]*6
all_results=[]; counts={}
for batch in BATCHES:
 results=[]
 if batch.get('manifest'):
  source=batch['root']/'verified-results.json'; values=json.loads(source.read_text())
  sources=[(value,source,pathlib.Path(value['directory'])) for value in values]
 else:
  sources=[(json.loads(path.read_text()),path,path.parent) for path in sorted(batch['root'].glob('*/*/*/result.json'))]
 expected={(path,tokens,group) for path in DEVICES for tokens in batch['tokens'] for group in batch['groups']}
 actual={(value['path'],value['tokens_per_peer'],value.get('tokens_per_wqe',1)) for value,source,case in sources}
 assert actual==expected and len(sources)==len(expected),'Missing or extra successful cases: '+batch['id']
 for saved,source,case in sources:
  try: results.append(recompute(batch,saved,source,case))
  except Exception as error: raise RuntimeError('Recompute failed: '+batch['id']+'/'+saved['path']+'/tokens'+str(saved['tokens_per_peer'])+'/wqe'+str(saved.get('tokens_per_wqe',1))+': '+str(error)) from error
 (batch['root']/'doorbell-poll-results.json').write_text(json.dumps(results,indent=2))
 counts[batch['id']]=len(results); all_results.extend(results)
assert len(all_results)==58
DEST.mkdir(exist_ok=True)
full=dict(metric='doorbell_to_tail_cqe_poll',recomputed_from_existing_samples=True,verified_case_count=58,batch_counts=counts,batches=[{key:value for key,value in batch.items() if key not in ('root','manifest')} for batch in BATCHES],cases=all_results)
(DEST/'all-results.json').write_text(json.dumps(full,indent=2))
columns=['batch','path','tokens_per_peer','tokens_per_wqe','cores_per_rank','jettys_created_per_rank','wqes_per_rank','system_GBps_mean','system_us_mean','rank0_GBps_mean','rank1_GBps_mean','rank2_GBps_mean','rank3_GBps_mean','rank_mean_average_GBps']
compact=[]
for value in all_results:
 compact.append([value['batch'],value['path'],value['tokens_per_peer'],value['tokens_per_wqe'],value['cores_per_rank'],value['jettys_created_per_rank'],value['wqes_per_rank'],value['system_send_GBps']['mean'],value['system_duration_us']['mean'],*[v['send_GBps']['mean'] for v in value['per_rank']],value['rank_mean_average_GBps']])
with (DEST/'bandwidth-summary.csv').open('w',newline='') as output:
 writer=csv.writer(output); writer.writerow(columns); writer.writerows(compact)
payload=dict(metric='doorbell_to_tail_cqe_poll',recomputed_from_existing_samples=True,verified_case_count=58,batch_counts=counts,batch_revisions={b['id']:b['revision'] for b in BATCHES},warmup=10,measured=50,token_bytes=4096,rank_window='min doorbell to max tail CQE within rank',system_window='calibrated min doorbell to max tail CQE across ranks',devices=DEVICES,columns=columns,rows=compact,saved_summary=str(DEST/'all-results.json'),saved_csv=str(DEST/'bandwidth-summary.csv'))
encoded=json.dumps(payload,ensure_ascii=True)
assert len(encoded.encode())<21000,'Selected return statistics exceed bounded export size'
print(encoded)
'''


def main():
    source=STAGE/'recompute_all_doorbell_poll.py'
    source.write_text(REMOTE,encoding='utf-8')
    remote='/root/ubx79-74a12b6-KT2oHFa3'
    upload=subprocess.run(['scp','-q','-o','BatchMode=yes',str(source),'root@90.90.93.79:'+remote+'/'],capture_output=True,text=True,timeout=30)
    assert upload.returncode==0,upload.stderr[-1200:]
    result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.79','python3 '+shlex.quote(remote+'/recompute_all_doorbell_poll.py')],capture_output=True,text=True,timeout=120)
    (STAGE/'doorbell-poll-all-output.log').write_text(result.stdout+result.stderr,encoding='utf-8')
    assert len(result.stdout.encode())<22000
    print(result.stdout,end='')
    if result.returncode: raise RuntimeError(result.stderr[-2400:])


if __name__=='__main__': main()
