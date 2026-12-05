import os
from pathlib import Path
import subprocess
import json
worktree=Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
remote=r'''set -e
cd /home/h30059441/tilexr-pr271-81bb1db4
python3 - <<'PY'
import json,re
from pathlib import Path
root=Path('results/qualification-4p')
pre=json.loads((root/'idle-before.json').read_text())
receipt=json.loads((root/'receipt.json').read_text())
assert sorted(x['device'] for x in pre)==[0,1,2,3]
assert all(x['idle'] and x['exit_code']==0 and 'No process in device.' in x['raw'] for x in pre)
assert receipt['exit_code']==0
log=(root/'run.log').read_text(errors='replace')
assert re.search(r'check_result\s*[:=]\s*success',log,re.I), 'no explicit correctness success'
print(json.dumps({'scope':'read-only saved evidence; no NPU launch','pre_run_occupancy':pre,'qualification_receipt':receipt,'log_line_count':len(log.splitlines()),'qualification_log':log[-12000:],'installed_cli_help':Path('logs/unitest-help.log').read_text(errors='replace')[:6500]}))
PY
'''
command=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(worktree/'tools/tssh/tssh.cmd'),'-C','green-daf-primary','--connect-timeout','8','--timeout','40','-I','--','bash','-s']
r=subprocess.run(command,input=remote.encode(),capture_output=True,timeout=60)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode('utf-8',errors='replace')[:28000],'stderr':r.stderr.decode('utf-8',errors='replace')[:1000]}))
raise SystemExit(0 if r.returncode==0 else 3)
