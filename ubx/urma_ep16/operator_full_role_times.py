"""Summarize sender-role entry/exit durations from retained core-total measurements."""
import argparse
import json
from pathlib import Path
import re
import runpy

QUERY=r'''import json,pathlib,statistics,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2];bs=int(sys.argv[3]);folder=root/('operator-full-'+trial)/('groups4-bs'+str(bs))
summary=json.loads((folder/'summary.json').read_text());assert summary['status']=='PASS' and summary['bs']==bs
roles={'rdma':lambda c:c<32 and c%8>=4,'urma':lambda c:c<32 and c%8<4,'receiver':lambda c:c>=32}
values={role:[] for role in roles};per_rank={role:[] for role in roles}
for rank in range(16):
 rows=[json.loads(line) for line in (folder/f'rank{rank}.jsonl').read_text().splitlines() if line.strip()]
 assert [row['round'] for row in rows]==list(range(61)) and all(row['verified'] and row['profile_mode']=='core-total' and row['bs']==bs for row in rows)
 for role,select in roles.items():
  samples=[]
  for row in rows[10:60]:
   cores=[c for c in row['cores'] if select(c['core'])]
   assert len(cores)==(24 if role=='receiver' else 16)
   assert all(c['status']==0 and c['events']==0 and c['end']>=c['begin']>0 for c in cores)
   samples.append(max(c['end']-c['begin'] for c in cores)/1000)
  values[role].extend(samples);per_rank[role].append(statistics.mean(samples))
out={'read_only':True,'bs':bs,'evidence':str(folder),'measured_rounds':50,'ranks':16,
 'scope':'per rank-round maximum core exit-minus-entry within each role;800 equally weighted rank-round samples;includes own CQ reclaim and DMA drain;not doorbell-to-CQ latency',
 'roles':{role:{'cores_per_rank':24 if role=='receiver' else 16,'mean_us':statistics.mean(samples),
                 'median_us':statistics.median(samples),'min_sample_us':min(samples),'max_sample_us':max(samples),
                 'min_rank_mean_us':min(per_rank[role]),'max_rank_mean_us':max(per_rank[role])}
          for role,samples in values.items()}}
print(json.dumps(out,separators=(',',':')))
'''


def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    assert re.fullmatch('[0-9a-f]{40}',args['revision']) and re.fullmatch('trial[0-9]+',args['trial'])
    assert args['bs'] in (32,64,128,256,512)
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-','/root/ubx-ep16-urma-'+args['revision'][:12],args['trial'],str(args['bs'])],QUERY.encode(),timeout=120)
    Path('operator-full-role-times.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'retained role timing read failed; local log retained'
    print(result.stdout.decode().strip())


if __name__=='__main__':
    main()
