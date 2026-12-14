"""Read last observed CQE times from the passed RDMA14 detailed trial."""
import argparse
import json
from pathlib import Path
import runpy


QUERY = r'''import json,pathlib,statistics
revision='14db114da6f544d3145363e04028ec7e7f97c5da'
root=pathlib.Path('/root/ubx-ep16-urma-'+revision[:12]);folder=root/'operator-full-trial51205'
assert (root/'build-revision').read_text().strip()==revision
summary=json.loads((folder/'summary.json').read_text())
assert summary['status']=='PASS' and summary['bs']==512 and summary['rdma_percent_requested']==14
assert summary['clock_aligned'] is True and summary['profile_mode']=='standard' and summary['receiver_quiet_us']==0
case=folder/'groups4-bs512';samples={};per_rank={}
for rank in range(16):
 rows=[json.loads(line) for line in (case/f'rank{rank}.jsonl').read_text().splitlines() if line.strip()]
 assert len(rows)==61 and [r['round'] for r in rows]==list(range(61)) and all(r['verified'] is True for r in rows)
 values={}
 for row in rows[10:60]:
  assert row['profile_mode']=='standard' and row['bs']==512 and row['receiver_quiet_us']==0 and row['clock_aligned']
  cores=row['cores'];assert len(cores)==56 and all(c['status']==0 for c in cores)
  origin=min(c['begin'] for c in cores if c['core']<32)
  for role in ('rdma','urma'):
   qs=[q for q in row['queues'] if q['wqes'] and (q['core']%8>=4)==(role=='rdma')]
   assert qs and all(q['status']==0 and q['completed']==q['producer'] and
                    0<q['begin']<=q['end']<=q['cq_observed']<=q['cq_poll_end'] for q in qs)
   bell=max(q['end'] for q in qs);observed=max(q['cq_observed'] for q in qs)
   metrics={role+'_last_doorbell_us':(bell-origin)/1000,
            role+'_last_cq_observed_us':(observed-origin)/1000,
            role+'_last_cq_poll_end_us':(max(q['cq_poll_end'] for q in qs)-origin)/1000,
            role+'_last_cq_minus_last_doorbell_us':(observed-bell)/1000}
   for key,value in metrics.items():values.setdefault(key,[]).append(value);samples.setdefault(key,[]).append(value)
 per_rank[str(rank)]={key:statistics.mean(values) for key,values in values.items()}
result={'read_only':True,'revision':revision,'evidence':str(case),'bs':512,'rdma_percent_requested':14,
        'receiver_quiet_us':0,'formal_rounds':50,'ranks':16,'samples':800,
        'scope':'per rank-round latest CQ observation of each transport; arithmetic mean over16x50 samples',
        'origin':'earliest sender entry on the same rank','means_us':{key:statistics.mean(values) for key,values in samples.items()},
        'per_rank_means_us':per_rank,
        'limitation':'software CQ observation time; URMA polls after issuing its own MEM relay tasks; not the NIC physical completion timestamp'}
value=json.dumps(result,separators=(',',':'));assert len(value.encode())<16000;print(value)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-'],QUERY.encode(),timeout=120)
    Path('operator-full-cq-timing.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'CQ timing extraction failed; see retained green log'
    value=json.dumps(json.loads(result.stdout),separators=(',',':'));assert len(value.encode())<16000
    Path('operator-full-cq-timing.green.json').write_text(value,encoding='utf-8');print(value)


if __name__=='__main__':main()
