"""Read800formalrank-roundsamplespercase;CQobservationsandtruecoreexit,notunrecordedDMAstamps."""
import argparse
import json
from pathlib import Path
import runpy

QUERY=r'''import json,pathlib,statistics
cases={}
for percent,revision,trial in [(13,'a2fbcfc164c8517e9a18055ce1c77af4f424df1f','trial51202'),(14,'5ec5eaaee3c6375841643bacf5f4ed6568da872a','trial51206')]:
 root=pathlib.Path('/root/ubx-ep16-urma-'+revision[:12]);folder=root/('operator-full-'+trial);case=folder/'groups4-bs512'
 assert (root/'build-revision').read_text().strip()==revision
 summary=json.loads((folder/'summary.json').read_text());assert summary['status']=='PASS' and summary['rdma_percent_requested']==percent
 values={};round_values={};per_rank={}
 for rank in range(16):
  rows=[json.loads(s) for s in (case/f'rank{rank}.jsonl').read_text().splitlines() if s.strip()]
  assert len(rows)==61 and all(r['verified'] for r in rows);samples={}
  for row in rows[10:60]:
   assert row['round'] in range(10,60) and row['bs']==512 and row['receiver_quiet_us']==0
   assert row['profile_mode']=='standard' and row['clock_aligned'] and not row['trace_enabled']
   assert len(row['cores'])==56 and all(c['status']==0 and c['end']>=c['begin'] for c in row['cores'])
   start=min(c['begin'] for c in row['cores']);metric={}
   for transport in ('urma','rdma'):
    qs=[q for q in row['queues'] if q['wqes'] and (q['core']%8>=4)==(transport=='rdma')]
    assert qs and all(q['status']==0 and q['completed']==q['producer'] and q['cq_observed']>0 for q in qs)
    metric[transport+'_last_cq_observed_us']=(max(q['cq_observed'] for q in qs)-start)/1000
   senders=[c for c in row['cores'] if c['core']<32 and c['core']%8<6]
   dedicated=[c for c in row['cores'] if c['core']>=32]
   helpers=[c for c in row['cores'] if c['core']<32 and c['core']%8>=6]
   assert (len(senders),len(dedicated),len(helpers))==(24,24,8)
   for name,cores in [('sender_relay_last_core_exit_us',senders),('dedicated_receiver_last_core_exit_us',dedicated),
      ('helper_receiver_last_core_exit_us',helpers),('rank_span_us',row['cores'])]:
    metric[name]=(max(c['end'] for c in cores)-start)/1000
   for name,value in metric.items():
    values.setdefault(name,[]).append(value);samples.setdefault(name,[]).append(value)
    round_values.setdefault(row['round'],{}).setdefault(name,[]).append(value)
  assert all(len(v)==50 for v in samples.values())
  per_rank[str(rank)]={k:statistics.mean(v) for k,v in samples.items()}
 assert all(len(v)==800 for v in values.values())
 cases[str(percent)]={'revision':revision,'trial':trial,'evidence':str(case),'samples':800,
   'mean_us':{k:statistics.mean(v) for k,v in values.items()},'per_rank_mean_us':per_rank}
print(json.dumps({'read_only':True,'rounds':'10..59','ranks':16,'samples_per_case':800,
 'origin':'earliestlocalcoreentry;sameoriginforallcolumns','aggregation':'perrankroundlatestinrole,arithmeticmeanover16ranksx50rounds',
 'exit_scope':'coreexitafterownCQreclaimandDMAdrain;notMemDrainEndorReceiveDrainEnd,whichwerenotrecordedintheformal50rounds',
 'cases':cases,'difference13_minus14_us':{k:cases['13']['mean_us'][k]-v for k,v in cases['14']['mean_us'].items()}},separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-'],QUERY.encode(),timeout=120)
    Path('operator-full-compare13-14-formal-means.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'formalroundreadfailed;nodatasetmutated;norerun'
    value=json.dumps(json.loads(result.stdout),separators=(',',':'));assert len(value.encode())<18000
    print(value)


if __name__=='__main__':main()
