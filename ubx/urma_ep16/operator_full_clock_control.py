"""Release authorized occupancy, verify idle, then diagnose one historical calibrator; no operator run."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args=={'host':'root@90.90.93.79'}
    folder=Path(__file__).resolve().parent;remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    work=Path('operator-full-d595cca85ba8-clock-control1').resolve();work.mkdir();os.chdir(work)
    label='operator-full-d595cca85ba8-clock-control1-release'
    release=remote(args['host'],['python3','-I','-',label,'root-79'],(folder/'shared24/release_devices79.py').read_bytes(),timeout=160)
    Path('cleanup.green.log').write_bytes(release.stdout+release.stderr)
    assert release.returncode==0,'control cleanup failed; no calibration launched; receipt retained'
    cleanup=json.loads(release.stdout);assert cleanup['ready'] is True
    inventory={'version':1,'defaults':{'user':'root','devices':list(range(16)),'probe_timeout_seconds':30},
               'environments':[{'name':'clock-control','host':'90.90.93.79'}]}
    env=Path('env-list.json');env.write_text(json.dumps(inventory))
    probe=subprocess.run([sys.executable,str(folder/'npu_status_check.py'),str(env),'--wait-timeout','120','--interval','5'],capture_output=True,timeout=150)
    Path('idle.green.log').write_bytes(probe.stdout+probe.stderr)
    assert probe.returncode==0 and json.loads(probe.stdout)['safe_to_use'],'control devices busy or unknown; no calibration launched'
    original=(folder/'operator_full_clock_calibrate_remote.py').read_text()
    code=('ORIGINAL='+repr(original)+'\n').encode()+(folder/'operator_full_clock_control_remote.py').read_bytes()
    command=['python3','-','/root/ubx-ep16-urma-a2fbcfc164c8','trial99001',
             '/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install']
    payload=b'set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh\n'+shlex.join(command).encode()+b" <<'CLOCK_CONTROL'\n"+code+b'\nCLOCK_CONTROL\n'
    run=remote(args['host'],['bash','-s'],payload,timeout=300)
    Path('control.green.log').write_bytes(run.stdout+run.stderr)
    assert run.returncode==0,'control diagnostic failed; retain logs; no operator launched'
    result=json.loads(run.stdout)
    result['cleanup']={'ready':True,'signaled_pids':sorted({x['pid'] for x in cleanup['signals']})}
    value=json.dumps(result,separators=(',',':'));assert len(value.encode())<10000
    print(value)


if __name__=='__main__':main()
