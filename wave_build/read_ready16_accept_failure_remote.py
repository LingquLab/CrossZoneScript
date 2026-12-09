import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-p3-ready16-graph-mem-ab-8c9e19e-v1')
p=json.loads((root/'screen-receipt.json').read_text())
log=root/'bs256-baseline_mem-eager.log';lines=log.read_text(errors='replace').splitlines()
evidence=[]
for i,line in enumerate(lines):
 if any(key in line for key in ('Root Cause','exitcode','Signal ','SIGTERM','SIGKILL','RuntimeError:','AssertionError:','ValueError:','ImportError:','Error:')):
  evidence.append(dict(line=i+1,text=line[:350]))
# Numerical/profile evidence already written before process shutdown remains separate.
output=root/'bs256-baseline_mem-eager'
reports=[json.loads(f.read_text()) for f in output.glob('bs-*-rank-mean.json')]
correct=[json.loads(f.read_text()) for f in output.glob('rank-*/bs-*-correctness.json')]
report=dict(read_only=True,device_launch=False,test_reexecuted=False,status=p['status'],completed=p['completed'],active=p.get('active'),log_bytes=log.stat().st_size,evidence=evidence[:8]+evidence[-6:],correctness_files=len(correct),rank_mean_files=len(reports))
for summary in reports:report['saved_measurement']={k:summary.get(k) for k in ('bs','clock_quality','execution_mode','slow_mean_us','med_mean_us','slow_p99_us','samples')}
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096;print(text)
