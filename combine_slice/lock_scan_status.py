"""Read saved results and current locked scan stage without starting any NPU work."""
import argparse,json,sys
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text())
 here=Path(__file__).resolve().parent;sys.path.insert(0,str(here));root=Path.cwd()
 import run,split_status
 execution=root/'runs/combine-slice-lock-scan/1/execution'
 assert json.loads((execution/'script-source.json').read_text())['commit']=='54e353199787f25bc31ca090f2aa75952dfe5025'
 driver=json.loads((execution/'execution.json').read_text())
 report=json.loads((root/'combine-slice-fresh-20261217-full.json').read_text())
 keys=['group','bs','p50_us','p95_us','batch_mean_max_rank_us','correctness','max_diff','urma_rows_correct','interference_detected','source_run_id']
 result=dict(read_only=True,new_npu_work=False,driver=driver,state=report['state'],completed_keys=report['completed_keys'],results=[{k:r[k] for k in keys if k in r} for r in report['results']],failed_jobs=report.get('failed_jobs',[]),pending_jobs=[j['id'] for j in report.get('pending_jobs',[])],last_attempts=report.get('attempts',[])[-5:],all_finished_owned_remaining_zero=report.get('all_finished_owned_remaining_zero'))
 active=root/'combine-slice-fresh-20261217-lock-scan-audit/active.json'
 if active.exists():
  current=json.loads(active.read_text());result['active']=current
  remote=split_status.REMOTE.replace("'npu_window_seconds']","'npu_window_seconds','lock_acquisition','resource_lock']")
  result['remote']=run.invoke(args,'RUN='+repr(current['run_id'])+'\nJOB='+repr(current['job'])+'\nATTEMPT='+str(current['attempt'])+'\nHOST='+repr(split_status.HOST)+'\n'+remote,50)
 if driver.get('exit_code') not in [None,0]:
  path=execution/'stderr.log';result['driver_errors']=[line[:350] for line in path.read_text(errors='replace').splitlines()[-4:]] if path.exists() else []
 (root/'combine-slice-lock-scan-status.json').write_text(json.dumps(result))
 encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<16000;print(encoded)
if __name__=='__main__':main()
