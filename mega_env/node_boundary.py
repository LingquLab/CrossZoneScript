"""Collect bounded diagnostics for the node-0 inspection failure."""
import argparse
import json
from pathlib import Path
import shlex
import sys
from pod_probe import run_jump
from check_pod import HOST_PY, CONTAINER_PY

JUMP = r'''
import json,subprocess,shlex,re
host='root@7.248.102.57'
base=['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','StrictHostKeyChecking=accept-new',host]
def check(label, command, timeout):
 try:
  p=subprocess.run(base+[command],capture_output=True,text=True,timeout=timeout)
  r={'check':label,'rc':p.returncode}
  if label=='minimal_node': r['stdout']=p.stdout[:2500]
  else:
   try: r['evidence']=json.loads(p.stdout)
   except Exception: r['stdout_json']=False
  # Exception type and bounded final message from our own diagnostic only.
  lines=p.stderr.splitlines()
  r['error_signals']=[s for s in ['Permission denied','Connection timed out','command not found','SyntaxError','NameError','TypeError','FileNotFoundError','ModuleNotFoundError','PermissionError','JSONDecodeError'] if s.lower() in p.stderr.lower()]
  r['exception_lines']=[line[:350] for line in lines if re.match(r'^(?:NameError|TypeError|FileNotFoundError|ModuleNotFoundError|SyntaxError|AttributeError|PermissionError|UnicodeDecodeError):',line)][-3:]
  return r
 except Exception as e: return {'check':label,'error_type':type(e).__name__}
results=[check('minimal_node', 'printf NODE_OK; id -un; command -v python3; python3 --version; docker inspect --format '+shlex.quote('{{.State.Status}}')+' deepep_test',25)]
if results[0].get('rc')==0:
 results.append(check('original_probe_error','python3 -c '+shlex.quote(HOST_PY),120))
print(json.dumps({'diagnostic_only':True,'results':results}))
'''

def main():
 p=argparse.ArgumentParser(); p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 host='CONTAINER_PY='+repr(CONTAINER_PY)+'\n'+HOST_PY
 jump='HOST_PY='+repr(host)+'\n'+JUMP
 try:
  data=json.loads(run_jump(args,'python3 -c '+shlex.quote(jump),timeout=165))
 except (Exception,SystemExit) as e:
  print(json.dumps({'diagnostic_only':True,'stage':'jump','error_type':type(e).__name__}))
  return 0
 print(json.dumps(data))
 return 0

if __name__=='__main__': sys.exit(main())
