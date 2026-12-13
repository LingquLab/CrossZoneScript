"""Reboot authorized .79 once, run the unchanged BS512 candidate, retain evidence locally."""
import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess

REVISION = '79ba0048a26574beeb8eb2ea98efc86b1ea0aff7'
PREFLIGHT = '''import json,os,pathlib,socket
assert os.geteuid()==0 and socket.gethostname()=='root-79'
required=['/usr/local/Ascend/cann-9.2.T101/set_env.sh',
'/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json',
'/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-source/.ubx-clock-revision',
'/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install/include/tilexr_straggler.h']
missing=[p for p in required if not pathlib.Path(p).is_file()]
assert not missing, 'missing prerequisite: '+repr(missing)
root=pathlib.Path('/root/ubx-ep16-urma-79ba0048a265')
if root.exists():
 assert (root/'build-status.txt').read_text().strip()=='complete 0', 'existing build incomplete; inspect rather than replay'
 assert (root/'build-revision').read_text().strip()=='79ba0048a26574beeb8eb2ea98efc86b1ea0aff7'
assert not (root/'operator-head-trial1').exists(), 'measurement exists; inspect rather than replay'
print(json.dumps(dict(host='root@90.90.93.79',prerequisites=True)))
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host'] == 'root@90.90.93.79' and args['revision'] == REVISION
    assert args['trial'] == 'trial1' and args['tail_diagnostics'] and not args['sq_diagnostics']
    assert not Path(args['directory']).exists(), 'trace destination exists; do not overwrite'
    win = Path(os.environ.get('WINDIR', 'C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh = str(win) if win.exists() else shutil.which('ssh')
    checked = subprocess.run([ssh, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12',
        '-o', 'StrictHostKeyChecking=yes', args['host'], shlex.join(['python3', '-I', '-'])],
        input=PREFLIGHT.encode(), capture_output=True, timeout=45)
    Path('server79-head-preflight.green.log').write_bytes(checked.stdout+checked.stderr)
    if checked.returncode:
        print(json.dumps(dict(phase='preflight',passed=False,reboot_issued=False,
                              npu_work_launched=False,evidence='server79-head-preflight.green.log')))
        return 10
    folder = Path(__file__).resolve().parent
    capture = io.StringIO()
    phase = 'reboot'
    try:
        with redirect_stdout(capture):
            runpy.run_path(str(folder/'operator_head_reboot184.py'), run_name='__main__')
            phase = 'build-test-collect'
            runpy.run_path(str(folder/'operator_head_measure_collect.py'), run_name='__main__')
    except BaseException as error:
        Path('server79-head-measurement.green.log').write_text(capture.getvalue(), encoding='utf-8')
        print(json.dumps(dict(phase=phase,completed=False,error_type=type(error).__name__,
                              evidence='server79-head-measurement.green.log',replayed=False)))
        return 10
    Path('server79-head-measurement.green.log').write_text(capture.getvalue(), encoding='utf-8')
    result = dict(host=args['host'],revision=REVISION,bs=512,groups=4,rank_count=16,
                  rounds=61,warmup=10,baseline_rounds=50,head_excludes_cq=True)
    for line in capture.getvalue().splitlines():
        row = json.loads(line)
        if 'reboot_confirmed' in row:
            result['reboot'] = row
        if 'built' in row:
            result['build'] = row
        if 'remote_exit' in row:
            result['run'] = {k:v for k,v in row.items() if k not in
                ('summary','logs','round_records','failure_samples','launch_error')}
            result['run']['ranks_with_log_errors'] = len(row.get('logs',{}))
            if row.get('summary'):
                result['summary'] = row['summary']
        if 'timeline' in row:
            result['trace'] = row
        if 'measurement_collected' in row:
            result.update(row)
    payload = json.dumps(result,separators=(',',':'))
    if len(payload.encode()) > 11000:
        result.pop('summary',None)
        result['large_summary_saved_locally'] = True
        payload = json.dumps(result,separators=(',',':'))
    assert len(payload.encode()) < 11000
    print(payload)
    return 0 if result.get('validation_passed') else 10


if __name__ == '__main__':
    raise SystemExit(main())
