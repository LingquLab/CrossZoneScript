"""Run only unexecuted segment cases, then compare against saved K0."""
from settings import load_request,evidence_dir
from pathlib import Path
import subprocess,sys,json
args,config=load_request();e=evidence_dir(config)
prior=json.loads((e/'cases/segments-r784-k0-summary.json').read_text())
assert prior['status']=='PASS' and prior['case']['segment_k']==0
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),*sys.argv[1:]],check=True)
audit=dict(args,cases=[prior['case'],*args['cases']]);path=e/'segment-resume-audit-args.json';path.write_text(json.dumps(audit))
subprocess.run([sys.executable,str(Path(__file__).parent/'audit_segments.py'),'--args-file',str(path)],check=True)
