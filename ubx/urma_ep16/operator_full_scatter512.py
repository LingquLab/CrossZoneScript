"""Run the approved BS512 quiet0 retry procedure; export rank core spans only."""
import argparse
import contextlib
import json
from pathlib import Path
import runpy
import traceback


QUERY = r'''import json,pathlib,statistics,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2]
case=root/('operator-full-'+trial)/'groups4-bs512'
per_rank={};rounds={i:[] for i in range(10,60)}
for rank in range(16):
 rows=[json.loads(line) for line in (case/f'rank{rank}.jsonl').read_text().splitlines() if line.strip()]
 assert len(rows)==61 and [r['round'] for r in rows]==list(range(61))
 values=[]
 for row in rows:
  assert row['verified'] is True and row['bs']==512 and row['receiver_quiet_us']==0
  assert row['profile_mode']=='core-total' and row['clock_aligned'] is True
  cores=row['cores'];assert len(cores)==56 and {c['core'] for c in cores}==set(range(56))
  assert all(c['status']==0 and c['events']==0 and c['dropped']==0 and 0<c['begin']<c['end'] for c in cores)
  if 10<=row['round']<60:
   elapsed=(max(c['end'] for c in cores)-min(c['begin'] for c in cores))/1000
   values.append(elapsed);rounds[row['round']].append(elapsed)
 per_rank[str(rank)]={'verified_rounds':len(rows),'measured_rounds':len(values),'mean_us':statistics.mean(values),
                     'median_us':statistics.median(values),'min_us':min(values),'max_us':max(values)}
means=[statistics.mean(values) for values in rounds.values()]
result={'evidence':str(case),'metric':'core_span_us','scope':'last core exit minus first core entry on each rank; excludes independent round barrier',
        'ranks':16,'measured_rounds':50,'mean_us':statistics.mean(means),'min_round_mean_us':min(means),
        'max_round_mean_us':max(means),'per_rank':per_rank,
        'round_means':[{'round':index,'rank_mean_us':statistics.mean(values)} for index,values in rounds.items()]}
print(json.dumps(result,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['bs']==512 and args['receiver_quiet_us']==0
    assert args['source_repository']=='Choasp/UBX' and args['clock_aligned'] is True and args['profile_mode']=='core-total'
    folder=Path(__file__).resolve().parent
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    label='operator-full-scatter-'+args['revision'][:12]+'-bs512'
    code=0;error=None
    with Path(label+'.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        try:invoke(folder/'operator_full_repeat_until_pass.py',args,label+'.args.json')
        except SystemExit as exc:code=exc.code or 0
        except Exception as exc:
            code=1;error=type(exc).__name__+': '+str(exc)[:180];traceback.print_exc()
    journal=Path('operator-full-rdma14-repeat-'+args['revision'][:12]+'-bs512.green.json')
    saved=json.loads(journal.read_text(encoding='utf-8')) if journal.is_file() else {}
    result={key:saved.get(key) for key in ('revision','host','bs','receiver_quiet_us','attempt_limit','attempts','passed',
                                          'phase','successful_trial','trace_directory','collection_completed','reboot')}
    result['exit_code']=code
    if error:result['error']=error
    if saved.get('passed'):
        summary=saved['summary'];assert summary['full_abi']==3 and summary['receiver_quiet_us']==0
        remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
        root='/root/ubx-ep16-urma-'+args['revision'][:12]
        query=remote(args['host'],['python3','-',root,saved['successful_trial']],QUERY.encode(),timeout=120)
        Path(label+'-rank-times.green.log').write_bytes(query.stdout+query.stderr)
        assert query.returncode==0,'rank span collection failed; retained local log'
        result['rank_timing']=json.loads(query.stdout)
        result['clock_entry_spread_us']=summary.get('clock_entry_spread_us')
        report=Path('operator-full-'+args['revision'][:12]+'-'+saved['successful_trial']+'.green.json')
        measured=json.loads(report.read_text(encoding='utf-8'))
        result['source_equivalence']=measured['operator_source_equivalence']
        result['artifacts']=measured['artifacts']
    value=json.dumps(result,separators=(',',':'));assert len(value.encode())<20000
    Path(label+'.green.json').write_text(value,encoding='utf-8')
    print(value,flush=True)
    raise SystemExit(code if code else (0 if saved.get('passed') else 10))


if __name__=='__main__':
    main()
