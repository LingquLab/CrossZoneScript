"""Read current driver, preserved rows and EP64 occupancy before a locked continuation."""
import argparse,json,sys
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text())
 root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here))
 import run,split_status,fresh_check
 execution=root/'runs/combine-slice-fresh-run/4/execution'
 assert json.loads((execution/'script-source.json').read_text())['commit']=='6fad1371b9f27b65d69a65331cfac519300c76e6'
 driver=json.loads((execution/'execution.json').read_text())
 report=json.loads((root/'combine-slice-fresh-20261217-full.json').read_text())
 result=dict(read_only=True,tests_started=False,driver=driver,state=report['state'],completed_keys=report['completed_keys'],failed_jobs=report.get('failed_jobs',[]),pending_jobs=[j['id'] for j in report.get('pending_jobs',[])])
 active=root/'combine-slice-fresh-20261217-idle-only-audit/active.json'
 if active.exists():
  current=json.loads(active.read_text());result['active']=current
  result['remote']=run.invoke(args,'RUN='+repr(current['run_id'])+'\nJOB='+repr(current['job'])+'\nATTEMPT='+str(current['attempt'])+'\nHOST='+repr(split_status.HOST)+'\n'+split_status.REMOTE,45)
 engine=run.load('preflight_engine',here.parent/'hybrid_bench/run.py')
 result['occupancy']=run.invoke(args,'NPU_SOURCE='+repr(engine.NPU_SOURCE)+'\nCPU='+repr(fresh_check.CPU)+'\n'+fresh_check.REMOTE,70)
 (root/'combine-slice-lock-recheck-20261217.json').write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))
if __name__=='__main__':main()
