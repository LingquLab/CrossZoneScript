"""Locate the existing EP16 recipe and check a compute-node launch route; no tests."""
import json
from pathlib import Path
import shlex

import abba_pushonly as abba
import tilexr1216_ep16 as driver
from preload_build import OPTS


def main():
    driver.OUTPUT=abba.OUTPUT
    saved=abba.progress('profile')
    assert not saved['controller_running'], 'PROFILE_CONTROLLER_ALREADY_RUNNING'
    recipe=str(abba.REMOTE)
    node_program='import json,pathlib,subprocess as sp\n'
    node_program+='recipe=pathlib.Path('+repr(recipe)+')\nopts='+repr(OPTS)+'\n'
    node_program+='''names=('controller.py','tilexr1216_ep16_controller.py','node_abba_pushonly.py',
 'abba_pushonly_common.py','abba_pushonly_bench.py','abba_pushonly_run_case.sh')
connection=sp.run(['ssh',*opts,'root@7.248.102.66','python3 -c '+__import__('shlex').quote('print("ABBA_PEER_SSH_OK")')],
 capture_output=True,text=True,timeout=20)
print(json.dumps(dict(stage='ABBA_NODE65_MANUAL_ENTRY_INVENTORY',recipe=str(recipe),
 files={name:(recipe/name).is_file() for name in names},peer_ssh_exit=connection.returncode,
 peer_ssh_ok=connection.stdout.strip()=='ABBA_PEER_SSH_OK',tests_started=0)))
'''
    program='import json,pathlib,shlex,subprocess as sp\n'
    program+='recipe=pathlib.Path('+repr(recipe)+')\nopts='+repr(OPTS)+'\nsource='+repr(node_program)+'\n'
    program+='''names=('controller.py','tilexr1216_ep16_controller.py','node_abba_pushonly.py',
 'abba_pushonly_controller_parallel03.py','abba_preflight_parallel03.py')
r=sp.run(['ssh',*opts,'root@7.248.102.65','python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
 input=source,capture_output=True,text=True,timeout=40)
rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
assert r.returncode==0 and len(rows)==1,'MANUAL_ENTRY_INVENTORY_FAILED'
print(json.dumps(dict(stage='ABBA_MANUAL_ENTRY_INVENTORY',bastion_recipe=str(recipe),
 bastion_files={name:(recipe/name).is_file() for name in names},node65=rows[0],tests_started=0)),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),
                          source=program,timeout=60,label='manual-entry-inventory')
    assert code==0 and len(rows)==1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
