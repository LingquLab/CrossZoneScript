"""只读统计trial3正常50轮的rank均值、P95和每轮最慢rank耗时。"""
import argparse
import json
from pathlib import Path
import runpy

QUERY=r'''import json,math,pathlib,statistics
root=pathlib.Path('/root/ubx-ep16-urma-8c9b4181d8bd')
assert (root/'build-revision').read_text().strip()=='8c9b4181d8bdd9b55b4a1f338a877ce666346cfa'
folder=root/'operator-full-trial3/groups4-bs512'
summary=json.loads((folder/'summary.json').read_text())
assert summary['status']=='PASS' and summary['clock_alignment']['enabled']
def p95(values):
    values=sorted(values);position=(len(values)-1)*.95;low=math.floor(position);high=math.ceil(position)
    return values[low]+(values[high]-values[low])*(position-low)
def stats(values):
    assert values and all(math.isfinite(value) and value>0 for value in values)
    return dict(samples=len(values),mean_us=statistics.mean(values),p95_us=p95(values),
                min_us=min(values),max_us=max(values))
rows={};per_rank=[];pooled=[]
for rank in range(16):
    records=[json.loads(line) for line in (folder/f'rank{rank}.jsonl').read_text().splitlines()]
    assert [row['round'] for row in records]==list(range(61)) and all(row['verified'] for row in records)
    rows[rank]=records
    measured=records[10:60]
    assert len(measured)==50 and not any(row['trace_enabled'] for row in measured)
    values=[row['full_elapsed_us'] for row in measured]
    pooled.extend(values);per_rank.append(dict(rank=rank,**stats(values)))
slowest=[]
for index in range(10,60):
    assert len({rows[rank][index]['clock_target'] for rank in range(16)})==1
    rank=max(range(16),key=lambda rank:rows[rank][index]['full_elapsed_us'])
    slowest.append(dict(round=index,rank=rank,elapsed_us=rows[rank][index]['full_elapsed_us']))
out=dict(read_only=True,revision='8c9b4181d8bdd9b55b4a1f338a877ce666346cfa',trial='trial3',
    measured_rounds='10..59',rank_count=16,metric='full_elapsed_us',
    scope='ACL event interval; calibration, sleep_at, independent barrier and Host validation/download excluded',
    p95_method='linear interpolation at (N-1)*0.95',rank_samples=stats(pooled),per_rank=per_rank,
    mean_of_rank_means_us=statistics.mean(row['mean_us'] for row in per_rank),
    slowest_rank_per_round=stats([row['elapsed_us'] for row in slowest]),
    slowest_round=max(slowest,key=lambda row:row['elapsed_us']))
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188'
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-I','-'],QUERY.encode(),timeout=90)
    Path('server188-trial3-statistics.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'saved measurement statistics unavailable'
    value=json.dumps(json.loads(result.stdout),separators=(',',':'))
    assert len(value.encode())<8000
    print(value)


if __name__=='__main__':
    main()
