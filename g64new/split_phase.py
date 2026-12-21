"""Strong correctness before physical W1 split 0-to-1-to-0 comparison."""
from settings import load_request,evidence_dir
from pathlib import Path
import subprocess,sys,json
args,config=load_request();e=evidence_dir(config)
checks=dict(args,cases=args['correctness_cases']);path=e/'split-correctness-args.json';path.write_text(json.dumps(checks))
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),'--args-file',str(path)],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'build_splitroutes.py'),*sys.argv[1:]],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'audit_split.py'),*sys.argv[1:]],check=True)
