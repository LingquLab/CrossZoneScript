"""Run dependent compile, distribution and all-idle candidate validation once."""
import argparse,json,subprocess,sys
from pathlib import Path
COMMIT='e64d89f30d26aa2542f1baa493c58b29892b1966'

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'));assert args=={'commit':COMMIT,'checks':30}
 saved=Path.cwd()/'rb-r6-pipeline';saved.mkdir(exist_ok=True)
 phases=[('preflight','previous_receipt.py',{},180),('compile','offline_compile_control.py',dict(host='ep64-63',commit=COMMIT),1540),('distribute','distribute.py',dict(commit=COMMIT),700),('run','control.py',dict(action='deploy-candidate',checks=30),3900)]
 for label,name,values,budget in phases:
  started=saved/(label+'-started.json');assert not started.exists(),'Read retained effects before recovery; never replay'
  argument=saved/(label+'-args.json');argument.write_text(json.dumps(values),encoding='utf-8')
  started.write_text(json.dumps(dict(commit=COMMIT)))
  process=subprocess.run([sys.executable,str(Path(__file__).parent/name),'--args-file',str(argument)],capture_output=True,timeout=budget)
  (saved/(label+'.stdout')).write_bytes(process.stdout);(saved/(label+'.stderr')).write_bytes(process.stderr)
  (saved/(label+'-execution.json')).write_text(json.dumps(dict(exit=process.returncode)))
  if process.returncode:
   lines=process.stderr.decode(errors='replace').splitlines()
   raise RuntimeError(json.dumps(dict(phase=label,exit=process.returncode,detail=lines[-1][:5500] if lines else 'See saved phase receipt')))
  records=[]
  for line in process.stdout.decode(errors='replace').splitlines():
   try:records.append(json.loads(line))
   except ValueError:pass
  assert records
  result=records[-1]
  if label in ('preflight','compile','distribute'):assert result['status']=='PASS' and result['commit']==COMMIT and not result['npu_workload_started']
  if label=='run':
   assert result['status'] in ('PASS','WAITING_FOR_IDLE')
   print(json.dumps(result))
  else:print(json.dumps(dict(phase=label,status='PASS',commit=COMMIT,npu_workload_started=False)),flush=True)
if __name__=='__main__':main()
