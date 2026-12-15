"""Read saved successful13/14% trials only; compare true DMA drain endpoints in detailedround60."""
import argparse
import json
from pathlib import Path
import runpy

QUERY=r'''import json,pathlib,statistics,sys
ids=json.loads(sys.argv[1]);cases={}
for percent,revision,trial in [(13,'a2fbcfc164c8517e9a18055ce1c77af4f424df1f','trial51202'),(14,'5ec5eaaee3c6375841643bacf5f4ed6568da872a','trial51206')]:
 root=pathlib.Path('/root/ubx-ep16-urma-'+revision[:12]);case=root/('operator-full-'+trial)/'groups4-bs512'
 assert (root/'build-revision').read_text().strip()==revision
 summary=json.loads((root/('operator-full-'+trial)/'summary.json').read_text())
 assert summary['status']=='PASS' and summary['full_abi']==4 and summary['rdma_percent_requested']==percent
 assert summary['bs']==512 and summary['receiver_quiet_us']==0 and summary['clock_aligned'] is True
 per_rank={};values={};formal={}
 for rank in range(16):
  rows=[json.loads(s) for s in (case/f'rank{rank}.jsonl').read_text().splitlines() if s.strip()]
  assert len(rows)==61 and all(r['verified'] for r in rows)
  row=rows[60];assert row['round']==60 and row['trace_enabled']
  assert len(row['cores'])==56 and all(c['events']>0 and c['dropped']==0 and c['status']==0 for c in row['cores'])
  origin=min(c['begin'] for c in row['cores']);by_core={c:[] for c in range(56)}
  for line in (case/f'rank{rank}.jsonl.trace.jsonl').read_text().splitlines():
   if not line.strip():continue
   point=json.loads(line);assert point['round']==60
   by_core[point['core']].append(point)
  for c in row['cores']:assert len(by_core[c['core']])==c['events']
  def endpoint(core,stage):
   hits=[p['tick'] for p in by_core[core] if p['meta']&0xffff==ids[stage]]
   assert len(hits)==1,(rank,core,stage,len(hits))
   return hits[0]
  metric={}
  for transport in ('urma','rdma'):
   qs=[q for q in row['queues'] if q['wqes'] and (q['core']%8>=4)==(transport=='rdma')]
   assert qs and all(q['status']==0 and q['cq_observed']>0 and q['completed']==q['producer'] for q in qs)
   metric[transport+'_last_cq_observed_us']=(max(q['cq_observed'] for q in qs)-origin)/1000
  senders=[c for c in range(32) if c%8<6];dedicated=list(range(32,56));helpers=[c for c in range(32) if c%8>=6]
  assert (len(senders),len(dedicated),len(helpers))==(24,24,8)
  group_values=[('sender_relay_drain_end_us',senders,'MemDrainEnd'),
   ('urma_relay_drain_end_us',[c for c in range(32) if c%8<4],'MemDrainEnd'),
   ('rdma_relay_drain_end_us',[c for c in range(32) if 4<=c%8<6],'MemDrainEnd'),
   ('dedicated_receiver_drain_end_us',dedicated,'ReceiveDrainEnd'),
   ('helper_receiver_drain_end_us',helpers,'ReceiveDrainEnd')]
  for name,cores,stage in group_values:
   ends={c:endpoint(c,stage) for c in cores};slowest=max(ends,key=ends.get)
   metric[name]=(ends[slowest]-origin)/1000
   metric[name+'_core']=slowest
  metric['all32_sender_cores_drain_end_us']=max(metric['sender_relay_drain_end_us'],metric['helper_receiver_drain_end_us'])
  metric['rank_span_us']=(max(c['end'] for c in row['cores'])-origin)/1000
  per_rank[str(rank)]=metric
  for name,value in metric.items():
   if not name.endswith('_core'):values.setdefault(name,[]).append(value)
  for r in rows[10:60]:
   start=min(c['begin'] for c in r['cores'] if c['core']<32)
   for transport in ('urma','rdma'):
    qs=[q for q in r['queues'] if q['wqes'] and (q['core']%8>=4)==(transport=='rdma')]
    formal.setdefault(transport+'_last_cq_observed_us',[]).append((max(q['cq_observed'] for q in qs)-start)/1000)
 cases[str(percent)]={'revision':revision,'trial':trial,'evidence':str(case),
  'round60_rank_mean_us':{k:statistics.mean(v) for k,v in values.items()},'per_rank_round60':per_rank,
  'formal50_cq_rank_round_mean_us':{k:statistics.mean(v) for k,v in formal.items()}}
print(json.dumps({'read_only':True,'cases':cases,
 'round60_scope':'round60 detailedtrace: perrank latest endpoint in role,mean across16ranks;origin earliest local core entry;independentbarrierexcluded',
 'sender_scope':'sender_relay=16URMA+8RDMA relaycores;helper_receiver=8RDMA outputcores;all32_sender_cores includes helpers',
 'formal_scope':'CQonly:mean across16ranks x50formalrounds;origin earliest sender entry;no formalround detaileddrain marks',
 'difference13_minus14_us':{k:cases['13']['round60_rank_mean_us'][k]-v for k,v in cases['14']['round60_rank_mean_us'].items()},
 'limit':'softwareCQobservation;DMAendpointisScalarobserveddraincompletion;round60isonesampleperrank,not50roundperformance'},separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    folder=Path(__file__).resolve().parent
    names=json.loads((folder/'operator_full_trace_stages.json').read_text())
    ids={v:int(k) for k,v in names.items()}
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    result=remote(args['host'],['python3','-',json.dumps(ids)],QUERY.encode(),timeout=180)
    Path('operator-full-compare13-14-drains.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'savedtrace read failed; no workload rerun; log retained'
    data=json.loads(result.stdout);text=json.dumps(data,separators=(',',':'))
    assert len(text.encode())<22000
    print(text)


if __name__=='__main__':main()
