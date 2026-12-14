"""Inspect NPU/namespace identity and clean only explicitly tagged benchmark processes."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

CONTAINER = r'''
import json,os,pathlib,signal,time
def owned():
 out=[]
 for p in pathlib.Path('/proc').glob('[0-9]*'):
  try:
   env=(p/'environ').read_bytes().split(b'\0')
   if ('MEGAMOE_TEST_RUN_ID='+RUN).encode() not in env or ('MEGAMOE_TEST_ROOT='+ROOT).encode() not in env:continue
   fields=(p/'stat').read_text().rsplit(')',1)[1].split()
   out.append({'pid':int(p.name),'start':fields[19],'comm':(p/'comm').read_text().strip()[:40]})
  except (OSError,ValueError,IndexError):pass
 return out
before=owned()
for sig in [signal.SIGTERM,signal.SIGKILL,signal.SIGKILL]:
 for row in owned():
  # Recheck both environment identity and start time immediately before signalling.
  if any(x['pid']==row['pid'] and x['start']==row['start'] for x in owned()):
   try:os.kill(row['pid'],sig)
   except ProcessLookupError:pass
 time.sleep(1)
after=owned()
p=pathlib.Path('/dev/shm')/(RUN+'-node'+str(INDEX))/'main/worker.log'
lines=p.read_text(errors='replace').splitlines() if p.is_file() else []
errors=[line[:260] for line in lines if any(s in line for s in ['Error:','error:','AssertionError','Traceback'])][-4:]
print(json.dumps({'node':INDEX,'before':before,'owned_remaining':len(after),'remaining':after,'log_errors':errors}))
'''

HOST=r'''
import json,os,pathlib,re,subprocess
root='/workspace/hybrid-e5b6781b-node'+str(INDEX)
q=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=10)
ids=[int(x) for x in re.findall(r'(?im)Process id\s*:\s*(\d+)',q.stdout)]
mapped=[]
for p in pathlib.Path('/proc').glob('[0-9]*'):
 try:
  env=(p/'environ').read_bytes().split(b'\0')
  if ('MEGAMOE_TEST_RUN_ID='+RUN).encode() not in env:continue
  status=(p/'status').read_text()
  ns=next((line.split()[1:] for line in status.splitlines() if line.startswith('NSpid:')),[])
  mapped.append({'host_pid':int(p.name),'namespace_pids':[int(x) for x in ns],'root_matches':('MEGAMOE_TEST_ROOT='+root).encode() in env})
 except (OSError,ValueError):pass
reported=[]
for pid in ids[:4]:
 p=pathlib.Path('/proc')/str(pid)
 row={'npu_reported_pid':pid,'host_proc_exists':p.exists()}
 try:
  env=(p/'environ').read_bytes().split(b'\0');row['host_tag_matches']=('MEGAMOE_TEST_RUN_ID='+RUN).encode() in env
 except OSError:row['host_env_readable']=False
 reported.append(row)
source='RUN='+repr(RUN)+'\nROOT='+repr(root)+'\nINDEX='+str(INDEX)+'\n'+CONTAINER
p=subprocess.run(['docker','exec','-i','deepep_test','python3','-'],input=source,text=True,capture_output=True,timeout=20)
result={'node':INDEX,'npu_query_rc':q.returncode,'reported':reported,'tagged_host_processes':mapped[:16],'container_query_rc':p.returncode}
if p.returncode==0:
 try:result['cleanup']=json.loads(p.stdout)
 except ValueError:result['cleanup_parse_error']=True
print(json.dumps(result))
'''

JUMP=r'''
import concurrent.futures,json,subprocess
def node(i):
 source='INDEX='+str(i)+'\nRUN='+repr(RUN)+'\nCONTAINER='+repr(CONTAINER)+'\n'+HOST
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+i),'python3 -'],input=source,text=True,capture_output=True,timeout=45)
  return json.loads(p.stdout) if p.returncode==0 else {'node':i,'ssh_rc':p.returncode}
 except Exception as e:return {'node':i,'error_type':type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(node,range(8)))
print(json.dumps({'run_id':RUN,'nodes':rows},separators=(',',':')))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'));run=args.pop('run_id')
 code='RUN='+repr(run)+'\nCONTAINER='+repr(CONTAINER)+'\nHOST='+repr(HOST)+'\n'+JUMP
 with tempfile.TemporaryFile() as stream:
  stream.write(code.encode());stream.seek(0)
  result=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=65))
 (Path.cwd()/'hybrid-process-recovery.json').write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))

if __name__=='__main__':main()
