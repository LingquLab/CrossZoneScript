"""Finish offline build and distribution before any resource waiting or device work."""
import argparse,json,subprocess,sys
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text())
 goal=json.loads((Path(__file__).parent/'goal.json').read_text())
 assert args=={'commit':goal['commit']}
 state=Path.cwd()/'rbp-reduce-prepare';state.mkdir(exist_ok=False)
 for name,arguments,timeout in [('build_control',dict(commit=goal['commit'],host='ep64-63'),1800),('prepare',args,1500),('precache_prepare',{},1500)]:
  path=state/(name+'-args.json');path.write_text(json.dumps(arguments))
  result=subprocess.run([sys.executable,str(Path(__file__).parent/(name+'.py')),'--args-file',str(path)],capture_output=True,timeout=timeout)
  (state/(name+'.stdout')).write_bytes(result.stdout);(state/(name+'.stderr')).write_bytes(result.stderr)
  (state/(name+'-execution.json')).write_text(json.dumps(dict(exit=result.returncode)))
  if result.returncode:
   lines=result.stderr.decode(errors='replace').splitlines()
   raise RuntimeError(json.dumps(dict(phase=name,exit=result.returncode,detail=lines[-1][-3500:] if lines else 'See saved phase receipt',npu_workload_started=False)))
  records=[]
  for line in result.stdout.decode(errors='replace').splitlines():
   try:records.append(json.loads(line))
   except ValueError:pass
  assert records and records[-1]['status']=='PASS'
  print(json.dumps(dict(phase=name,result=records[-1],npu_workload_started=False)),flush=True)

if __name__=='__main__':main()
