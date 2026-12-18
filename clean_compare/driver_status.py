"""Read the exact clean-comparison task receipt and saved progress, tolerating preparation races."""
import json
from pathlib import Path

root=Path.cwd();subject=root/'runs/small-bs-clean-run/1';execution=subject/'execution'
result=dict(read_only=True,new_npu_work=False,subject_task='small-bs-clean-run',subject_iteration=1,subject_exists=subject.exists(),execution_exists=execution.exists())
result['subject_files']=sorted(p.name for p in subject.iterdir()) if subject.exists() else []
result['execution_files']=sorted(p.name for p in execution.iterdir()) if execution.exists() else []
for name in ['execution.json','script-source.json']:
 p=execution/name
 if p.exists():
  data=json.loads(p.read_text());keep=['status','exit_code','pid','started','finished','commit','entry','sha256','error_code','phase']
  result[name]={k:data[k] for k in keep if k in data}
for name in ['small-bs-clean-20261218-full.json','small-bs-clean-20261218-audit/active.json']:
 p=root/name
 if p.exists():
  data=json.loads(p.read_text());keep=['state','completed_keys','failed_jobs','all_finished_owned_remaining_zero','run_id','job','attempt']
  result[name]={k:data[k] for k in keep if k in data}
result['prepare_report_exists']=(root/'small-bs-clean-20261218-prepare-deploy.json').exists()
p=execution/'stderr.log'
if p.exists():
 lines=p.read_text(errors='replace').splitlines()
 result['error_types']=[line[:450] for line in lines if line.startswith(('AssertionError','FileNotFoundError','ModuleNotFoundError','RuntimeError','ImportError'))][-3:]
(root/'small-bs-clean-driver-recovery-status.json').write_text(json.dumps(result))
print(json.dumps(result,separators=(',',':')))
