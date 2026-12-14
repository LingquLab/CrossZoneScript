"""Run one BS512 quiet0 detailed trial and export doorbell timing without ACL statistics."""
import argparse
import contextlib
import json
from pathlib import Path
import runpy


QUERY = r'''import json,pathlib,statistics,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2];round_end=int(sys.argv[3])
case=root/('operator-full-'+trial)/'groups4-bs512';values={};ranks={};spans=[]
for rank in range(16):
 rows=[json.loads(line) for line in (case/f'rank{rank}.jsonl').read_text().splitlines() if line.strip()]
 assert len(rows)==61 and [r['round'] for r in rows]==list(range(61))
 metrics={}
 for row in rows:
  assert row['verified'] and row['profile_mode']=='standard' and row['receiver_quiet_us']==0 and row['bs']==512
  assert row['clock_aligned'] and bool(row['trace_enabled'])==(row['round'] in (0,60))
  if not 10<=row['round']<60:continue
  origin=min(c['begin'] for c in row['cores'] if c['core']<32)
  cores={c['core']:c for c in row['cores']}
  for role in ('urma','rdma'):
   qs=[q for q in row['queues'] if q['wqes'] and (q['core']%8>=4)==(role=='rdma')]
   assert qs and all(0<q['begin']<=q['end'] and q['status']==0 and q['completed']==q['producer'] for q in qs)
   data={role+'_first_doorbell_us':(min(q['begin'] for q in qs)-origin)/1000,
         role+'_last_doorbell_us':(max(q['end'] for q in qs)-origin)/1000,
         role+'_last_own_core_doorbell_us':max(q['end']-cores[q['core']]['begin'] for q in qs)/1000}
   for name,value in data.items():metrics.setdefault(name,[]).append(value);values.setdefault(name,[]).append(value)
 points=[json.loads(line) for line in (case/f'rank{rank}.jsonl.trace.jsonl').read_text().splitlines() if line.strip()]
 ends=[p for p in points if p['round']==60 and p['meta']&0xffff==round_end]
 assert len(ends)==56 and {p['core'] for p in ends}==set(range(56))
 assert all(c['dropped']==0 and c['events']>0 for c in rows[-1]['cores'])
 span=(max(p['tick'] for p in ends)-min(c['begin'] for c in rows[-1]['cores']))/1000;spans.append(span)
 ranks[str(rank)]={'verified_rounds':61,'formal_doorbell_mean_us':{k:statistics.mean(v) for k,v in metrics.items()},
                   'detailed_round60_rank_span_us':span,'trace_events':len(points)}
result={'evidence':str(case),'ranks':16,'formal_rounds':50,'doorbell_origin':'earliest sender entry on the same rank',
        'doorbell_means_us':{k:statistics.mean(v) for k,v in values.items()},'per_rank':ranks,
        'detailed_round60_rank_span_mean_us':statistics.mean(spans),
        'rank_span_scope':'round60 last RoundEnd trace tick minus first core entry; includes detailed profiling; excludes independent barrier and trace export'}
print(json.dumps(result,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['bs']==512 and args['receiver_quiet_us']==0
    assert args['profile_mode']=='standard' and args['clock_aligned'] is True
    folder=Path(__file__).resolve().parent;label='operator-full-detail-'+args['revision'][:12]+'-'+args['trial']
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    code=0
    with Path(label+'.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        try:invoke(folder/'operator_full_build_measure.py',args,label+'.args.json')
        except SystemExit as exc:code=exc.code or 0
    report=Path('operator-full-'+args['revision'][:12]+'-'+args['trial']+'.green.json')
    saved=json.loads(report.read_text(encoding='utf-8'));summary=saved.get('summary') or {}
    passed=(saved.get('remote_exit')==0 and summary.get('status')=='PASS' and summary.get('profile_mode')=='standard'
            and summary.get('bs')==512 and summary.get('receiver_quiet_us')==0 and summary.get('clock_aligned') is True
            and summary.get('rdma_percent_requested')==14 and summary.get('full_abi')==3)
    result={'revision':args['revision'],'trial':args['trial'],'host':args['host'],'bs':512,'receiver_quiet_us':0,
            'profile_mode':'standard','passed':passed,'exit_code':code,'evidence':saved.get('evidence'),
            'trace_count':saved.get('trace_count'),'source_equivalence':saved.get('operator_source_equivalence'),
            'artifacts':saved.get('artifacts'),'trace_directory':args['directory'],'reboot':False}
    if passed:
        remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
        names=json.loads((folder/'operator_full_trace_stages.json').read_text())
        end=next(key for key,value in names.items() if value=='RoundEnd')
        query=remote(args['host'],['python3','-','/root/ubx-ep16-urma-'+args['revision'][:12],args['trial'],end],QUERY.encode(),timeout=120)
        Path(label+'-timing.green.log').write_bytes(query.stdout+query.stderr)
        assert query.returncode==0,'detailed timing read failed; retained local log'
        result['timing']=json.loads(query.stdout);result['clock_entry_spread_us']=summary.get('clock_entry_spread_us')
    else:result['logs']=saved.get('logs',{});result['launch_error']=saved.get('launch_error')
    value=json.dumps(result,separators=(',',':'));assert len(value.encode())<20000
    Path(label+'.green.json').write_text(value,encoding='utf-8');print(value,flush=True)
    raise SystemExit(code if code else (0 if passed else 10))


if __name__=='__main__':main()
