"""Read same-round CQ, sender exits and receiver phases from the passed detailed trace."""
import argparse
import json
from pathlib import Path
import runpy


QUERY = r'''import collections,json,pathlib,statistics,sys
ids=json.loads(sys.argv[1]);revision='14db114da6f544d3145363e04028ec7e7f97c5da'
root=pathlib.Path('/root/ubx-ep16-urma-'+revision[:12]);folder=root/'operator-full-trial51205';case=folder/'groups4-bs512'
assert (root/'build-revision').read_text().strip()==revision
summary=json.loads((folder/'summary.json').read_text());assert summary['status']=='PASS'
assert summary['bs']==512 and summary['rdma_percent_requested']==14 and summary['receiver_quiet_us']==0 and summary['profile_mode']=='standard'
formal=collections.defaultdict(list);samples=collections.defaultdict(list);phases=collections.defaultdict(list)
ranks={};last_roles=collections.Counter();after_cq=0
def role(core):return 'receiver' if core>=32 else 'rdma' if core%8>=4 else 'urma'
phase_names=('ReceiveCheckEnd','ReceiveLoadBegin','ReceiveLoadEnd','ReceivePayloadHandoffEnd','ReceiveIdentityEnd',
             'ReceiveOutputEnd','ReceivePollingEnd','ReceiveDrainBegin','ReceiveDrainEnd','ReceiveStatusEnd','ReceiveEnd','RoundEnd')
for rank in range(16):
 rows=[json.loads(s) for s in (case/f'rank{rank}.jsonl').read_text().splitlines() if s.strip()]
 assert len(rows)==61 and [r['round'] for r in rows]==list(range(61)) and all(r['verified'] is True for r in rows)
 for row in rows[10:60]:
  origin=min(c['begin'] for c in row['cores'] if c['core']<32)
  qs=[q for q in row['queues'] if q['wqes']]
  assert qs and all(q['status']==0 and q['completed']==q['producer'] and q['cq_observed'] for q in qs)
  receiver=max(c['end'] for c in row['cores'] if c['core']>=32);cq=max(q['cq_observed'] for q in qs)
  formal['receiver_body_end_us'].append((receiver-origin)/1000)
  formal['last_outbound_cq_us'].append((cq-origin)/1000)
  formal['receiver_body_after_last_outbound_cq_us'].append((receiver-cq)/1000)
  after_cq+=receiver>cq
 row=rows[60];cores={c['core']:c for c in row['cores']};origin=min(c['begin'] for c in cores.values() if c['core']<32)
 points=[json.loads(s) for s in (case/f'rank{rank}.jsonl.trace.jsonl').read_text().splitlines() if s.strip()]
 assert points and all(p['round']==60 for p in points)
 by_core=collections.defaultdict(list)
 for point in points:by_core[point['core']].append(point)
 assert set(by_core)==set(range(56)) and all(c['status']==0 and c['dropped']==0 and c['events']>0 for c in cores.values())
 ends={}
 for core,items in by_core.items():
  hits=[p['tick'] for p in items if p['meta']&0xffff==ids['RoundEnd']]
  assert len(hits)==1;ends[core]=hits[0]
 last=max(ends.values());last_cores=sorted(c for c,t in ends.items() if t==last)
 last_roles[','.join(sorted({role(c) for c in last_cores}))]+=1
 critical_receiver=max(range(32,56),key=ends.get)
 metrics={name+'_last_core_end_us':(max(t for c,t in ends.items() if role(c)==name)-origin)/1000 for name in ('rdma','urma','receiver')}
 metrics['rank_end_us']=(last-origin)/1000
 metrics['rank_span_us']=(last-min(c['begin'] for c in cores.values()))/1000
 for name in ('rdma','urma'):
  qs=[q for q in row['queues'] if q['wqes'] and role(q['core'])==name]
  assert qs and all(0<q['cq_observed']<=ends[q['core']] for q in qs)
  cq=max(q['cq_observed'] for q in qs)
  metrics[name+'_last_cq_observed_us']=(cq-origin)/1000
  metrics['rank_end_after_'+name+'_cq_us']=(last-cq)/1000
 receiver_phases={}
 for name in phase_names:
  hits=[p['tick'] for p in by_core[critical_receiver] if p['meta']&0xffff==ids[name]]
  if hits:receiver_phases[name]=(max(hits)-origin)/1000;phases[name].append(receiver_phases[name])
 for key,value in metrics.items():samples[key].append(value)
 ranks[str(rank)]={'last_cores':last_cores,'last_roles':[role(c) for c in last_cores],
                   'last_receiver_core':critical_receiver,'times_us':metrics,'last_receiver_phase_times_us':receiver_phases}
result={'read_only':True,'revision':revision,'evidence':str(case),'origin':'earliest sender entry on the same rank',
        'round60':{'last_role_rank_counts':dict(last_roles),'mean_times_us':{k:statistics.mean(v) for k,v in samples.items()},
                   'last_receiver_phase_mean_times_us':{k:statistics.mean(v) for k,v in phases.items()},'per_rank':ranks},
        'formal50':{'samples':800,'mean_times_us':{k:statistics.mean(v) for k,v in formal.items()},
                    'receiver_body_after_last_outbound_cq_samples':after_cq,
                    'receiver_end_scope':'receiver body CoreResult.end before local epoch join; not exact exit'},
        'limits':['CQ covers outbound network requests; not all local incoming payloads or MEM second hop',
                  'phase points are scalar-observed boundaries; overlapping pipeline windows are not additive',
                  'only round60 has full-stage tail evidence; no independent barrier or trace export included']}
value=json.dumps(result,separators=(',',':'));assert len(value.encode())<23000;print(value)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'));assert args['host']=='root@90.90.93.79'
    folder=Path(__file__).resolve().parent
    ids={value:int(key) for key,value in json.loads((folder/'operator_full_trace_stages.json').read_text()).items()}
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    result=remote(args['host'],['python3','-',json.dumps(ids)],QUERY.encode(),timeout=120)
    Path('operator-full-tail-timing.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'same-round tail extraction failed; retained green log'
    value=json.dumps(json.loads(result.stdout),separators=(',',':'));assert len(value.encode())<23000
    Path('operator-full-tail-timing.green.json').write_text(value,encoding='utf-8');print(value)


if __name__=='__main__':main()
