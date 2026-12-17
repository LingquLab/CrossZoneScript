"""Resume only the unstarted phase; preserve serial preflight failures."""
import argparse
import json
from pathlib import Path
import shlex

import abba_pushonly as abba
from abba_pushonly_common import PIN
import tilexr1216_ep16 as driver


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path)
    args=parser.parse_args()
    params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<={'phase'}
    phase=params.get('phase','perf')
    assert phase in ('perf','profile')
    driver.OUTPUT=abba.OUTPUT
    setup=json.loads((abba.OUTPUT/'setup-receipt.json').read_text(encoding='utf-8'))
    assert len(setup['nodes'])==4 and all(row['exit_code']==0 for row in setup['nodes'])
    if phase=='profile':
        perf=json.loads((abba.OUTPUT/'perf-summary.json').read_text(encoding='utf-8'))
        assert perf['stage']=='ABBA_PERFORMANCE_COMPLETE' and perf['native_revision']==PIN
    saved=abba.progress(phase)
    assert not saved['controller_running'],'ABBA_CONTROLLER_STILL_RUNNING'
    if saved['completed']:
        abba.export(saved,phase)
        return 0
    files={name:Path(__file__).with_name(name).read_text() for name in
           ('abba_preflight_parallel03.py','abba_pushonly_controller_parallel03.py')}
    program='from pathlib import Path\nroot=Path('+repr(str(abba.REMOTE))+')\nfiles='+repr(files)+'\n'
    program+='for name,text in files.items():\n p=root/name\n assert not p.exists() or p.read_text()==text\n p.write_text(text)\n'
    program+="print('{\"stage\":\"ABBA_PARALLEL_PREFLIGHT_READY\"}')\n"
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                            timeout=45,label=phase+'-parallel03-deploy')
    assert code==0 and len(rows)==1
    code,_=driver.relay('python3 '+str(abba.REMOTE/'abba_pushonly_controller_parallel03.py')+' --phase '+phase,
                        timeout=3400,label=phase+'-parallel03-run')
    saved=abba.progress(phase)
    if code:
        print(json.dumps(dict(stage='ABBA_PHASE_INCOMPLETE',phase=phase,exit_code=code,
            completed_cases=len(saved['completed']),nodes=saved['nodes'])),flush=True)
        return code
    abba.export(saved,phase)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
