"""One serial phase: new-job baseline/correctness, then route-ratio scan."""
import subprocess,sys,json
from pathlib import Path
from settings import load_request,evidence_dir
args,config=load_request();e=evidence_dir(config)
baseline=dict(args,cases=args['baseline_cases'])
p=e/'baseline-round1-args.json';p.write_text(json.dumps(baseline))
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),'--args-file',str(p)],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'build_routes.py'),*sys.argv[1:]],check=True)
