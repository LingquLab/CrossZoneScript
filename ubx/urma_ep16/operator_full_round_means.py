"""Read arithmetic means per measured round from one passed full-operator trial."""
import argparse
import json
from pathlib import Path
import re
import runpy

QUERY = r'''import json,pathlib,statistics,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2];case=root/('operator-full-'+trial)/'groups4-bs512'
summary=json.loads((case/'summary.json').read_text());assert summary['status']=='PASS'
assert summary['profile_mode']=='core-total' and summary['rdma_percent_requested']==14
rows=json.loads((case/'round_metrics.json').read_text());assert [r['round'] for r in rows]==list(range(10,60))
keys=('core_total_max_us','core_span_us','full_elapsed_us','round_barrier_us')
rounds=[]
for row in rows:
 ranks=row['ranks'];assert set(ranks)==set(map(str,range(16)))
 rounds.append({'round':row['round'],**{key:statistics.mean(v[key] for v in ranks.values()) for key in keys}})
aggregate={key:{'mean':statistics.mean(r[key] for r in rounds),
                'min_round_mean':min(r[key] for r in rounds),
                'max_round_mean':max(r[key] for r in rounds)} for key in keys}
print(json.dumps({'read_only':True,'evidence':str(case),'ranks':16,'measured_rounds':50,
                 'scope':'per-round arithmetic mean across16 ranks; overall mean across50 measured rounds10..59',
                 'aggregate':aggregate,'rounds':rounds},separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    assert re.fullmatch('[0-9a-f]{40}',args['revision']) and re.fullmatch('trial[0-9]+',args['trial'])
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-','/root/ubx-ep16-urma-'+args['revision'][:12],args['trial']],QUERY.encode(),timeout=120)
    Path('operator-full-round-means.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'saved round means read failed; local log retained'
    value=result.stdout.decode().strip();assert len(value.encode())<20000
    print(value)


if __name__=='__main__':
    main()
