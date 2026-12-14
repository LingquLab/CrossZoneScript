"""Read retained build/run evidence for one full-operator attempt without starting work."""
import argparse
import json
from pathlib import Path
import re
import runpy

QUERY = r'''import collections,json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2];output=root/('operator-full-'+trial);case=output/'groups4-bs512'
result={'evidence':str(output),'read_only':True,'ranks':{}}
receipt=root.parent/('operator-full-'+root.name.rsplit('-',1)[1]+'-'+trial+'-release.json')
if receipt.is_file():
 data=json.loads(receipt.read_text())
 result['cleanup']={k:data.get(k) for k in ('ready','phase','configuration_changed')}
 result['cleanup'].update(before_process_count=len(data.get('before',{}).get('processes',{})),
                          after_process_count=len(data.get('after',{}).get('processes',{})),
                          signaled_pids=sorted({row['pid'] for row in data.get('signals',[])}))
calibration=root/('operator-full-'+trial+'-clock')/'clock-calibration'
result['clock_model_count']=len(list(calibration.glob('local*.model')))

for name in ('build-status.txt','build-revision','build-mode'):
 p=root/name
 if p.is_file():result[name]=p.read_text().strip()
for name in ('summary.json','partial_summary.json'):
 p=output/name if name=='summary.json' else case/name
 if p.is_file():
  data=json.loads(p.read_text());result[name]={k:v for k,v in data.items() if k not in ('ranks','traces')}
log=root/('operator-full-'+trial+'-run.log')
if log.is_file():
 lines=log.read_text(errors='replace').splitlines()
 result['runner_tail']=[re.sub(r'[\x00-\x1f\x7f]',' ',s)[-240:] for s in lines[-6:]]
for rank in range(16):
 item={};path=case/f'rank{rank}.jsonl'
 rows=[]
 if path.is_file():
  for line in path.read_text().splitlines():
   try:rows.append(json.loads(line))
   except json.JSONDecodeError:pass
 item['records']=len(rows);item['verified_rounds']=sum(r['verified'] for r in rows)
 if rows:
  r=rows[-1];item.update(round=r['round'],verified=r['verified'],profile_mode=r.get('profile_mode'),elapsed=r['full_elapsed_us'])
  item['core_status']=dict(collections.Counter(str(c['status']) for c in r['cores']))
  item['queue_status']=dict(collections.Counter(str(q['status']) for q in r['queues']))
  item['receiver_status']=dict(collections.Counter(map(str,r['receiver_status'])))
  item['incomplete_queues']=sum(q['completed']!=q['producer'] for q in r['queues'])
  item['clock_start_lag_us']=[min(c['begin']-r['clock_local_deadline'] for c in r['cores'])/1000,max(c['begin']-r['clock_local_deadline'] for c in r['cores'])/1000] if r.get('clock_aligned') else None
  item['core_events']=sum(c['events'] for c in r['cores'])
  item['queue_timing_nonzero']=sum(any(q.get(k,0) for k in ('begin','end','cq_poll_begin','cq_observed','cq_poll_end','polls')) for q in r['queues'])
 log=case/f'rank{rank}.log'
 if log.is_file():
  hits=[re.sub(r'[\x00-\x1f\x7f]',' ',s)[-200:] for s in log.read_text(errors='replace').splitlines() if re.search(r'validation|mismatch|fail|missed|invalid|error|timeout|deadline',s,re.I)]
  item['errors']=list(dict.fromkeys(hits))[:2]
 trace=case/f'rank{rank}.jsonl.trace.jsonl'
 if trace.is_file():item['trace_records']=len(trace.read_text().splitlines())
 result['ranks'][str(rank)]=item
p=root/'operator-source-equivalence.json'
if p.is_file():result['source_equivalence']=json.loads(p.read_text())
value=json.dumps(result,separators=(',',':'));assert len(value.encode())<15000
print(value)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host'] in ('root@90.90.93.79','root@90.90.93.184')
    assert re.fullmatch('[0-9a-f]{40}',args['revision']) and re.fullmatch('trial[0-9]+',args['trial'])
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-','/root/ubx-ep16-urma-'+args['revision'][:12],args['trial']],QUERY.encode(),timeout=120)
    Path('operator-full-attempt-read.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'retained evidence read failed; local log retained'
    print(result.stdout.decode().strip())


if __name__=='__main__':
    main()
