"""Read the original-order and scatter BS512 trials using identical doorbell formulas."""
import argparse
import json
from pathlib import Path
import runpy


QUERY = r'''import json,pathlib,statistics
cases=[('original','826cda36a6d64df3a68d58fef31a921fd89b3906','trial1',13),
       ('scatter','14db114da6f544d3145363e04028ec7e7f97c5da','trial51205',14)]
result={'read_only':True,'bs':512,'measured_rounds':50,'samples_per_case':800,
        'scope':'per rank-round first/last doorbell; mean over16 ranks x50 rounds10..59',
        'origin':'earliest sender entry on the same rank','cases':{}}
for name,revision,trial,percent in cases:
 root=pathlib.Path('/root/ubx-ep16-urma-'+revision[:12]);folder=root/('operator-full-'+trial)
 assert (root/'build-revision').read_text().strip()==revision
 summary=json.loads((folder/'summary.json').read_text())
 assert summary['status']=='PASS' and summary['bs']==512 and summary['rdma_percent_requested']==percent
 assert summary['clock_aligned'] is True and summary['source_sges']==[3712,96]
 assert summary['fixture_sha256']=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
 case=folder/'groups4-bs512';samples={};ranks={};legacy_profile=False;legacy_quiet=False
 for rank in range(16):
  rows=[json.loads(line) for line in (case/f'rank{rank}.jsonl').read_text().splitlines() if line.strip()]
  assert len(rows)==61 and [r['round'] for r in rows]==list(range(61)) and all(r['verified'] is True for r in rows)
  values={}
  for row in rows[10:60]:
   assert row['clock_aligned'] is True and row.get('bs',summary['bs'])==512
   if 'profile_mode' in row:assert row['profile_mode']=='standard'
   else:assert name=='original';legacy_profile=True
   if 'receiver_quiet_us' in row:assert row['receiver_quiet_us']==0
   else:assert name=='original';legacy_quiet=True
   cores={c['core']:c for c in row['cores']}
   assert len(cores)==56 and all(c['status']==0 for c in cores.values())
   origin=min(c['begin'] for c in cores.values() if c['core']<32)
   for role in ('urma','rdma'):
    qs=[q for q in row['queues'] if q['wqes'] and (q['core']%8>=4)==(role=='rdma')]
    assert qs and all(0<q['begin']<=q['end'] and q['status']==0 and q['completed']==q['producer'] for q in qs)
    metrics={role+'_first_doorbell_us':(min(q['begin'] for q in qs)-origin)/1000,
             role+'_last_doorbell_us':(max(q['end'] for q in qs)-origin)/1000,
             role+'_last_own_core_doorbell_us':max(q['end']-cores[q['core']]['begin'] for q in qs)/1000}
    for key,value in metrics.items():values.setdefault(key,[]).append(value);samples.setdefault(key,[]).append(value)
  ranks[str(rank)]={key:statistics.mean(values) for key,values in values.items()}
 result['cases'][name]={'revision':revision,'rdma_percent_requested':percent,'evidence':str(case),
       'verified_rounds_per_rank':61,'legacy_profile_field_absent':legacy_profile,'legacy_quiet_field_absent':legacy_quiet,
       'means_us':{key:statistics.mean(values) for key,values in samples.items()},'per_rank_means_us':ranks}
old=result['cases']['original']['means_us'];new=result['cases']['scatter']['means_us']
result['scatter_minus_original_us']={key:new[key]-old[key] for key in old}
result['comparison_limit']='historical batches; RDMA token selection13% vs14%; not a controlled reorder-only comparison'
value=json.dumps(result,separators=(',',':'));assert len(value.encode())<22000;print(value)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-'],QUERY.encode(),timeout=120)
    Path('operator-full-doorbell-history.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'historical doorbell extraction failed; see retained green log'
    data=json.loads(result.stdout);value=json.dumps(data,separators=(',',':'));assert len(value.encode())<22000
    Path('operator-full-doorbell-history.green.json').write_text(value,encoding='utf-8');print(value)


if __name__=='__main__':main()
