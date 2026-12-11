"""Rebuild the baseline worker's private provider; retain baseline kernels and shared runtime."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    path=parser.parse_args().args_file.resolve();args=json.loads(path.read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188' and args['bs']==512
    assert args['revision']=='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
    assert args['private_provider_revision']=='3cd06b0f40d222adcddae35a2205113fde7219be'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    setup='set -e\nsource /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1\nexec python3 -\n'
    repair=args.get('repair_calibrator_permissions',False);assert isinstance(repair,bool)
    if repair:
        assert args['baseline_attempt']==14
        payload=Path(__file__).with_name('baseline512_calibrator_permissions.py').read_bytes()
    else:
        manifest=Path(__file__).with_name('baseline512_private_provider_manifest.json').read_text(encoding='ascii')
        payload=b'MANIFEST = '+repr(manifest).encode('ascii')+b'\n'
        payload+=Path(__file__).with_name('baseline512_private_provider_remote.py').read_bytes()
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
                           args['host'],shlex.join(['bash','-lc',setup])],
                          input=payload,
                          capture_output=True,timeout=900)
    log=Path('ep16-baseline-private-provider-prepare.green.log');log.write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'private-provider preparation failed; saved '+str(log)+'; '+result.stderr.decode(errors='replace')[-1600:]
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('baseline512.py')),'--args-file',str(path)],
                          capture_output=True,timeout=720)
    Path('ep16-baseline-private-provider-run.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError('private-provider baseline failed; '+result.stderr.decode(errors='replace')[-2300:])
    print(result.stdout.decode().strip())


if __name__=='__main__':main()
