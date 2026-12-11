"""Execute the retained EP16 BS512 baseline once and report its original outcome."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args=={'host':'root@90.90.93.188','revision':'ccfe74629aad0a1dc612fec11df6ac2bca5269b6','bs':512}
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    setup='''set -e
source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1
export LD_LIBRARY_PATH=/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/runtime-install/lib:/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/runtime-install/lib64:/root/ubx-ep16-hybrid-ccfe74629aad/dispatch-build:"${LD_LIBRARY_PATH:-}"
exec python3 -
'''
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',args['host'],shlex.join(['bash','-lc',setup])],
                          input=Path(__file__).with_name('baseline512_remote.py').read_bytes(),capture_output=True,timeout=650)
    log=Path('ep16-baseline-bs512-ccfe746-11.green.log');log.write_bytes(result.stdout+result.stderr)
    if result.returncode:
        try:
            row=json.loads(result.stdout)
            detail=json.dumps({k:row[k] for k in ('phase','error','verified_rounds_per_rank','worker_error_patterns','clock_models')},separators=(',',':'))
        except (ValueError,KeyError):detail=result.stderr.decode(errors='replace')[-1600:]
        raise RuntimeError('BS512 baseline failed; saved '+str(log)+'; '+detail)
    row=json.loads(result.stdout);assert row['test_passed'] and row['revision']==args['revision']
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
