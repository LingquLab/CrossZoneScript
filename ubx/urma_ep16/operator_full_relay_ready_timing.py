"""Read the final readiness checks of URMA sender/relay cores in round60."""
import argparse
import json
from pathlib import Path
import runpy


QUERY = r'''import json,pathlib,statistics,sys
stage=int(sys.argv[1]);pending_end=int(sys.argv[2]);revision='14db114da6f544d3145363e04028ec7e7f97c5da'
root=pathlib.Path('/root/ubx-ep16-urma-'+revision[:12]);folder=root/'operator-full-trial51205';case=folder/'groups4-bs512'
assert (root/'build-revision').read_text().strip()==revision
summary=json.loads((folder/'summary.json').read_text())
assert summary['status']=='PASS' and summary['bs']==512 and summary['rdma_percent_requested']==14
assert summary['profile_mode']=='standard' and summary['receiver_quiet_us']==0
ranks={};rank_latest=[];core_times=[]
for rank in range(16):
 rows=[json.loads(line) for line in (case/f'rank{rank}.jsonl').read_text().splitlines() if line.strip()]
 assert len(rows)==61 and [r['round'] for r in rows]==list(range(61)) and all(r['verified'] is True for r in rows)
 row=rows[60];cores={c['core']:c for c in row['cores']};assert len(cores)==56
 origin=min(c['begin'] for c in cores.values() if c['core']<32)
 points=[json.loads(line) for line in (case/f'rank{rank}.jsonl.trace.jsonl').read_text().splitlines() if line.strip()]
 assert points and all(p['round']==60 for p in points)
 values={};empty=[]
 for core in range(32):
  if core%8>=4:continue
  assert cores[core]['status']==0 and cores[core]['dropped']==0 and cores[core]['events']>0
  checks=[p for p in points if p['core']==core and p['meta']&0xffff==stage]
  if not checks:
   pending=[p for p in points if p['core']==core and p['meta']&0xffff==pending_end]
   assert len(pending)==1 and pending[0]['meta']>>32==0
   empty.append(core);continue
  last=max(checks,key=lambda p:p['tick']);assert last['meta']>>32==0
  value=(last['tick']-origin)/1000;values[str(core)]=value;core_times.append(value)
 assert values
 latest=max(values.values());rank_latest.append(latest)
 ranks[str(rank)]={'checked_sender_cores':len(values),'empty_relay_cores':empty,
   'last_check_us':latest,'last_check_cores':[int(c) for c,v in values.items() if v==latest],
   'mean_core_last_check_us':statistics.mean(values.values()),'per_core_last_check_us':values}
result={'read_only':True,'revision':revision,'evidence':str(case),'bs':512,'rdma_percent_requested':14,'receiver_quiet_us':0,
        'round':60,'origin':'earliest sender entry on the same rank','stage':'RelayCheckEnd; final waiting count is0',
        'scope':'16 URMA sender/relay cores per rank; RDMA cores have no payload readiness scan',
        'mean_rank_last_check_us':statistics.mean(rank_latest),'mean_core_last_check_us':statistics.mean(core_times),
        'checked_sender_core_samples':len(core_times),'per_rank':ranks,
        'limitation':'one detailed round only; scalar observation of final relay readiness check, not NIC arrival timestamp'}
value=json.dumps(result,separators=(',',':'));assert len(value.encode())<16000;print(value)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'));assert args['host']=='root@90.90.93.79'
    folder=Path(__file__).resolve().parent
    ids={value:key for key,value in json.loads((folder/'operator_full_trace_stages.json').read_text()).items()}
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    result=remote(args['host'],['python3','-',ids['RelayCheckEnd'],ids['RelayPendingEnd']],QUERY.encode(),timeout=120)
    Path('operator-full-relay-ready-timing.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'sender relay readiness extraction failed; retained green log'
    value=json.dumps(json.loads(result.stdout),separators=(',',':'));assert len(value.encode())<16000
    Path('operator-full-relay-ready-timing.green.json').write_text(value,encoding='utf-8');print(value)


if __name__=='__main__':main()
