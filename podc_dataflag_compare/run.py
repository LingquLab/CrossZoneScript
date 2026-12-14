"""Execute one foreground comparison chunk only after offline deployment passes."""
import json
from constants import ROOT
from transport import WORK,jump

def main():
 source='import json,pathlib,subprocess\nroot=pathlib.Path('+repr(ROOT)+');ready=json.loads((root/"offline-state.json").read_text());assert ready["pass_"]\np=subprocess.run(["python3","-B",str(root/"retry_bastion.py")],capture_output=True,text=True,timeout=6500)\nassert p.stdout.strip(),"No controller summary: "+p.stderr[-1000:]\nprint(p.stdout.strip())'
 state=jump(source,6540);(WORK/'retry-state.json').write_text(json.dumps(state,indent=2),encoding='utf-8');print(json.dumps(state));return 0 if state.get('pass_') else 1

if __name__=='__main__':raise SystemExit(main())
