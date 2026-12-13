"""Read bounded evidence from an existing full-operator attempt; never launch work."""
import argparse
import json
from pathlib import Path
import re
from operator_full_run import remote

QUERY = r'''import json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);folder=root/('operator-full-'+sys.argv[2])/'groups4-bs512'
out={'evidence':str(folder),'ranks':{}}
for rank in (0,3,9):
 item={};log=folder/('rank'+str(rank)+'.log')
 if log.is_file():
  lines=[re.sub(r'[\x00-\x1f\x7f]',' ',v)[-180:] for v in log.read_text(errors='replace').splitlines()]
  relevant=[v for v in lines if re.search(r'validation|mismatch|failure|failed|exception|status|MEM arena|HostAgree',v,re.I)]
  item['log']=list(dict.fromkeys([v for v in relevant if 'MEM arena' in v][:1]+[v for v in relevant if re.search(r'validation|mismatch',v,re.I)][:8]+relevant[-1:]))
 result=folder/('rank'+str(rank)+'.jsonl')
 if result.is_file():
  rows=[json.loads(v) for v in result.read_text().splitlines()]
  if rows:
   row=rows[-1];item.update(round=row['round'],verified=row['verified'],elapsed=row['full_elapsed_us'])
   item['bad_cores']=[{'core':v['core'],'status':v['status']} for v in row['cores'] if v['status']]
   item['bad_queues']=[{k:v[k] for k in ('core','local_queue','peer','status','requests','wqes','first','producer','completed','cq')} for v in row['queues'] if v['status'] or v['completed']!=v['producer']]
   item['receiver_status']=row['receiver_status']
 failure=folder/('rank'+str(rank)+'.jsonl.failure.json')
 if failure.is_file():
  snap=json.loads(failure.read_text());item['failure_rc']={k:v for k,v in snap.items() if k.endswith('_rc')}
  item['receiver_words']=[{'receiver':i,'words':v} for i,v in enumerate(snap.get('receiver_words',[])) if any(v)][:1]
 out['ranks'][str(rank)]=item
value=json.dumps(out,separators=(',',':'));assert len(value.encode())<24000
print(value)
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['host'] in ('root@90.90.93.184','root@90.90.93.79')
 assert re.fullmatch('[0-9a-f]{40}',args['revision']) and re.fullmatch('trial[0-9]+',args['trial'])
 root='/root/ubx-ep16-urma-'+args['revision'][:12]
 result=remote(args['host'],['python3','-',root,args['trial']],QUERY.encode(),timeout=120)
 Path('operator-full-failure.green.log').write_bytes(result.stdout+result.stderr)
 if result.returncode:
  print(json.dumps({'evidence_read':False,'remote_exit':result.returncode,'diagnostic':result.stderr.decode(errors='replace')[-1600:]}));return
 print(result.stdout.decode().strip())

if __name__=='__main__':main()
