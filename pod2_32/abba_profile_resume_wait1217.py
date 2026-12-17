"""Wait for the original idle pair, then run only the unstarted profiling case."""
import json
from pathlib import Path
import shlex

import abba_pushonly as abba
from abba_pushonly_common import PIN
import tilexr1216_ep16 as driver


def main():
    driver.OUTPUT=abba.OUTPUT
    performance=json.loads((abba.OUTPUT/'perf-summary.json').read_text(encoding='utf-8'))
    assert performance['stage']=='ABBA_PERFORMANCE_COMPLETE' and performance['native_revision']==PIN
    saved=abba.progress('profile')
    assert not saved['controller_running'],'PROFILE_CONTROLLER_STILL_RUNNING'
    if saved['completed']:
        abba.export(saved,'profile')
        return 0
    assert saved['controller_state']['status']=='EXITED' and saved['controller_state']['exit_code']==3
    assert saved['nodes']==performance['nodes']==[65,66]
    source=Path(__file__).with_name('abba_profile_idle_wait1217.py').read_text()
    program='from pathlib import Path\np=Path('+repr(str(abba.REMOTE/'abba_profile_idle_wait1217.py'))+')\n'
    program+='text='+repr(source)+'\nassert not p.exists() or p.read_text()==text\np.write_text(text)\n'
    program+="print('{\"stage\":\"ABBA_PROFILE_IDLE_WAIT_READY\"}')\n"
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                            timeout=45,label='profile-wait20m-deploy')
    assert code==0 and len(rows)==1
    code,_=driver.relay('python3 '+str(abba.REMOTE/'abba_profile_idle_wait1217.py'),
                        timeout=3400,label='profile-wait20m-run')
    saved=abba.progress('profile')
    if code:
        print(json.dumps(dict(stage='ABBA_PROFILE_WAIT_INCOMPLETE',exit_code=code,
            completed_cases=len(saved['completed']),nodes=saved['nodes'])),flush=True)
        return code
    abba.export(saved,'profile')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
