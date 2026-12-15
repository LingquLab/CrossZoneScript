"""Read bounded worker-native crash evidence and matching process logs only."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

CPU=r'''
import json,pathlib,re
base=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
p=base/'worker.log';text=p.read_text(errors='replace');assert len(text)<100000
lines=text.splitlines()
patterns=['terminate called','what():','c10::Error','Fatal Python','SIGABRT','[ERROR]','error:','Exception:','RuntimeError:','timeout','Watchdog','watchdog']
indices=[i for i,line in enumerate(lines) if any(s in line for s in patterns)]
selected=sorted({j for i in indices for j in range(max(0,i-1),min(len(lines),i+3))})
snippets=[dict(line=i+1,text=lines[i][:650]) for i in selected[:18]]
frames=[line[:450] for line in lines if 'frame #' in line or ('File "' in line and 'site-packages/torch/multiprocessing' not in line)][:8]
cfg=json.loads((base/'config.json').read_text()) if (base/'config.json').exists() else {}
pids=set(re.findall(r'PID:\s*(\d+)',text))
pids.update(re.findall(r'\[PID:\s*(\d+)\]',text))
plog=[]
for pid in sorted(pids)[:8]:
 for directory in ['/root/ascend/log/debug/plog','/root/ascend/log/run/plog']:
  for path in sorted(pathlib.Path(directory).glob('plog-'+pid+'*'+PLOG_HOUR+'*'))[-2:]:
   if not path.is_file():continue
   with path.open('rb') as stream:
    stream.seek(max(0,path.stat().st_size-64000));content=stream.read().decode(errors='replace')
   errors=[line[:600] for line in content.splitlines() if '[ERROR]' in line or 'exception' in line.lower()]
   if errors:plog.append(dict(name=path.name,errors=errors[:2]))
print(json.dumps(dict(node=NODE,log_bytes=p.stat().st_size,native_snippets=snippets,frames=frames,plog=plog[:2])))
'''
REMOTE=r'''
import concurrent.futures,json,subprocess
def one(node):
 code='NODE='+str(node)+'\nRUN='+repr(RUN)+'\nLABEL='+repr(LABEL)+'\nPLOG_HOUR='+repr(PLOG_HOUR)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],input=code,text=True,capture_output=True,timeout=35)
 assert p.returncode==0,'CRASH_READ_FAILED_NODE_'+str(node)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(nodes=nodes)))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text());root=Path.cwd();here=Path(__file__).resolve().parent
    iteration=args.get('subject_iteration',8);assert iteration in [8,9]
    identity=json.loads((root/'runs/combine-slice-run'/str(iteration)/'execution/script-source.json').read_text())
    expected={8:'c4f58ad3b02d2c5c37b08288d00cf67336ac7158',9:'3f001ea6332e5ed60e75a6d7854c0fe5b3557f54'}
    assert identity['commit']==expected[iteration]
    report=json.loads((root/'combine-slice-full.json').read_text());last=report['last_attempt']
    prefix='clock-retry' if iteration==8 else 'after-probe'
    assert last['run_id'].startswith('combine-slice-e5b6781b-20261215-'+prefix+'-a')
    worker=last['workers'][-1];assert all(n['owned_remaining']==0 for n in worker['nodes'])
    sys.path.insert(0,str(here));spec=importlib.util.spec_from_file_location('slice_native_crash_runner',here/'run.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    result=m.invoke(args,'RUN='+repr(last['run_id'])+'\nLABEL='+repr(worker['label'])+'\nPLOG_HOUR='+repr('2026121513' if iteration==8 else '2026121514')+'\nCPU='+repr(CPU)+'\n'+REMOTE,60)
    result.update(read_only=True,tests_started=False,run_id=last['run_id'])
    (root/f'combine-slice-iteration{iteration}-native-crash.json').write_text(json.dumps(result))
    for n in result['nodes']:
        n['native_snippets']=n['native_snippets'][:6]
        n['frames']=n['frames'][:3]
        n['plog']=n['plog'][:1]
    encoded=json.dumps(result,separators=(',',':'))
    if len(encoded.encode())>=15000:
        for n in result['nodes']:n['native_snippets']=n['native_snippets'][:3];n['frames']=[]
        encoded=json.dumps(result,separators=(',',':'))
    assert len(encoded.encode())<16000
    print(encoded)


if __name__=='__main__':main()
