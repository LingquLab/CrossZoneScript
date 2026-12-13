"""Read verified BS512 four-group operator-head results without running devices."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import hashlib,json,pathlib,statistics,sys
root=pathlib.Path(sys.argv[1]);run=root/sys.argv[2]
assert (root/'build-status.txt').read_text().strip()=='complete 0'
out={'evidence':str(run),'cases':[],'traces':{},'artifacts':{}}
for path in sorted(run.glob('groups4-bs512/summary.json')):
 s=json.loads(path.read_text());bs=s['bs'];assert s['groups']==4
 trace_files=list(path.parent.glob('rank*.jsonl.trace.jsonl'));assert len(trace_files)==16
 records=0;events=0
 for rank in range(16):
  rows=[json.loads(line) for line in (path.parent/f'rank{rank}.jsonl').read_text().splitlines()]
  assert len(rows)==s['rounds'] and all(row['verified'] for row in rows)
  assert [row['round'] for row in rows]==list(range(s['rounds']))
  assert all(bool(row['trace_enabled'])==(i==len(rows)-1) for i,row in enumerate(rows))
  records+=len(rows)
  p=path.parent/f'rank{rank}.jsonl.trace.jsonl';digest=hashlib.sha256(p.read_bytes()).hexdigest()
  assert digest==s['traces'][str(rank)]['sha256']
  trace=[json.loads(line) for line in p.read_text().splitlines()];assert all(x['round']==s['rounds']-1 for x in trace)
  assert {x['core'] for x in trace}==set(range(32));events+=len(trace)
 out['cases'].append({k:s[k] for k in ('bs','groups','rounds','baseline_rounds','aggregate','mean_rank_bytes','backend','bandwidth_scope')})
 out['cases'][-1].update(verified_rank_rounds=records,trace_files=len(trace_files),trace_events=events)
 if bs!=512:continue
 for transport in ('all','urma','rdma'):
  cores=[]
  for rank in s['traces'].values():
   cores.extend(v for c,v in rank['cores'].items() if transport=='all' or ((int(c)%8>=4)==(transport=='rdma')))
  stages={}
  for stage in ('input','selection','queue_prefetch','queue_prefetch_wait','histogram','prefix','stable','ordinals','control','control_publish','first_doorbell','last_doorbell'):
   values=[c['stages'][stage] for c in cores if stage in c['stages']]
   if values:stages[stage]={'median_us':statistics.median(values),'mean_us':statistics.mean(values),'min_us':min(values),'max_us':max(values)}
  encodes=[sum(q['encode_us'] for q in c['queues'].values()) for c in cores]
  stages['encode_total']={'median_us':statistics.median(encodes),'mean_us':statistics.mean(encodes),'min_us':min(encodes),'max_us':max(encodes)}
  out['traces'][transport]={'cores':len(cores),'stages':stages}
for name in ('ubx_operator_head','ubx_operator_head.o'):
 p=root/'dispatch-build'/name;out['artifacts'][name]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size}
assert {x['bs'] for x in out['cases']}=={512}
out['trace_note']='last detailed round only; scalar issue boundaries include trace overhead, normal head timings exclude trace'
print(json.dumps(out))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=json.loads(Path(p.parse_args().args_file).read_text())
 revision=a['revision'];trial=a['trial'];assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('trial[0-9]+',trial)
 root='/root/ubx-ep16-urma-'+revision[:12]
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.184',shlex.join(['python3','-',root,'operator-head-'+trial])],input=REMOTE.encode(),capture_output=True,timeout=90)
 Path('operator-head-four-group-report.green.log').write_bytes(r.stdout+r.stderr)
 assert r.returncode==0,'saved four-group result validation failed; green log saved'
 out=json.loads(r.stdout);out['revision']=revision;text=json.dumps(out);assert len(text.encode())<24000;print(text)
if __name__=='__main__':main()
