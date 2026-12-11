"""Classify the saved server84 occupancy error without SSH or device queries."""
import argparse
import hashlib
import json
from pathlib import Path

SESSION='85a94db2-3a94-40ae-9a34-715a35632a19'
TASK='ep16-server84-npu-occupancy-check'


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={}
    cwd=Path.cwd().resolve()
    roots=[p for p in (cwd,*cwd.parents) if p.name==SESSION and (p/'runs').is_dir()]
    assert len(roots)==1
    candidates=[roots[0]/'runs'/TASK/'1/execution/urma-ep16-occupancy.green.log',
                roots[0]/'urma-ep16-occupancy.green.log']
    found=[p for p in candidates if p.is_file()];assert found,'saved error log not found'
    # Prefer the task-specific log, since the session-level name is shared by older checks.
    path=found[0];assert path.stat().st_size<256*1024
    data=path.read_bytes();text=data.decode('utf-8',errors='replace').lower()
    known={'ssh_connection_timeout':'connection timed out',
           'ssh_connection_refused':'connection refused','ssh_no_route':'no route to host',
           'ssh_authentication_failed':'permission denied','ssh_host_key_rejected':'host key verification failed',
           'remote_python_failure':'traceback (most recent call last)',
           'npu_smi_missing':'npu-smi: command not found'}
    result={'host':'root@90.90.93.84','saved_only':True,'ssh_requests_made':0,
            'occupancy_available':False,'log_sha256':hashlib.sha256(data).hexdigest(),
            'error_kinds':[name for name,needle in known.items() if needle in text]}
    assert result['error_kinds'],'unrecognized saved error; do not infer idle devices'
    print(json.dumps(result,separators=(',',':')))


if __name__=='__main__':main()
