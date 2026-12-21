"""Existing-log audit, read-only counter inventory, then serial route scan."""
import subprocess,sys,json
from pathlib import Path
from settings import load_request,evidence_dir
args,config=load_request();e=evidence_dir(config)
prior=dict(args,cases=args['sparse_audit_cases']);path=e/'sparse-audit-args.json';path.write_text(json.dumps(prior))
subprocess.run([sys.executable,str(Path(__file__).parent/'audit_sparse.py'),'--args-file',str(path)],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'counter_capabilities.py'),*sys.argv[1:]],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'build_routes.py'),*sys.argv[1:]],check=True)
