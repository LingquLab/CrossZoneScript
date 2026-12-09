"""Read bounded first bootstrap errors and socket state for the failed planning case; perform no retries or cleanup."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
candidate=cfg['candidate'];assert re.fullmatch('[0-9a-f]{40}',candidate)
namespace=Path('ep32-planning-'+candidate[:7])
state=json.loads((namespace/'matrix-state.json').read_text())
assert state['status']=='FAILED'
match=re.fullmatch(r'run-([0-9a-f]{7})-bs(32|64|128|256)-(full|core-total)(-attempt[0-9]+)?',state['stage'])
assert match
short,bs,mode,suffix=match.groups();suffix=suffix or ''
directory=namespace/'cases'/(short+'-bs'+bs+'-'+mode+suffix)
active=json.loads((directory/'single-active-state.json').read_text())
arguments=json.loads((directory/'run-args.json').read_text())
port=arguments['port_base']+(32,64,128,256).index(int(bs))*1000
remote=r'''import collections,json,re,subprocess,sys
from pathlib import Path
root=Path(sys.argv[1]);out=root/('results-bs'+sys.argv[2]+'-'+sys.argv[3]+sys.argv[4]);port=int(sys.argv[5])
failures=[];final=collections.Counter()
for d in sorted(out.glob('rank*'),key=lambda p:int(p.name[4:])):
 p=d/'worker.log'
 if not p.is_file(): continue
 with p.open('rb') as stream: data=stream.read(2*1024*1024)
 lines=data.decode(errors='replace').splitlines()
 if lines: final[lines[-1][:150]]+=1
 bad=[i for i,line in enumerate(lines) if '[error]' in line.lower() or 'Address already in use' in line]
 if bad:
  i=bad[0]
  failures.append({'rank':int(d.name[4:]),'first_error':lines[i][:260],
      'context':[s[:230] for s in lines[max(0,i-2):i+3]],'final_line':lines[-1][:180]})
failures.sort(key=lambda r:r['first_error'])
selected=failures[:2]
result={'port':port,'first_errors':selected,'ranks_with_errors':len(failures),
        'final_line_counts':[{'line':line,'count':n} for line,n in final.items()][:6]}
for name in ('ip_local_port_range','ip_local_reserved_ports'):
 p=Path('/proc/sys/net/ipv4')/name
 result[name]=p.read_text().strip() if p.is_file() else 'unavailable'
p=subprocess.run(['ss','-H','-tanp'],capture_output=True,text=True,timeout=10)
connections=[]
if p.returncode==0:
 for line in p.stdout.splitlines():
  fields=line.split()
  if len(fields)<5: continue
  number=re.search(r':(\d+)$',fields[3])
  if number and port<=int(number.group(1))<=port+2050:
   connections.append(line[:230])
result['socket_query_exit']=p.returncode
result['scoped_connections']=connections[:6]
result['scoped_connection_count']=len(connections)
print(json.dumps(result,separators=(',',':')))
'''
def check(item):
 host,entry=item
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
   'python3 - '+entry['root']+' '+bs+' '+mode+' '+(suffix or 'none')+' '+str(port)],
   input=remote.replace("+sys.argv[4]", "+('' if sys.argv[4]=='none' else sys.argv[4])").encode(),capture_output=True,timeout=30)
 assert p.returncode==0,'Read-only bootstrap diagnosis failed'
 return {'host':host,'evidence':json.loads(p.stdout)}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 report={'stage':state['stage'],'hosts':list(pool.map(check,active['hosts'].items()))}
output=json.dumps(report,separators=(',',':'))
assert len(output.encode())<6500
print(output)
