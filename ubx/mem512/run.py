"""Stage the baseline on green, build and measure MEM512, save verified final traces."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import stage

HOST = stage.HOST
ROOT = stage.ROOT
OPTIONS = stage.OPTIONS

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    attempt = int(args.get('attempt',1))
    assert attempt > 0
    stage.main()
    win = Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh = str(win) if win.is_file() else shutil.which('ssh')
    scp = str(win.with_name('scp.exe')) if win.is_file() else shutil.which('scp')
    log = Path(f'mem512-attempt{attempt}.log')
    def call(argv,timeout=120):
        result = subprocess.run(argv,capture_output=True,timeout=timeout)
        with log.open('ab') as stream:
            stream.write(result.stdout)
            stream.write(result.stderr)
        assert result.returncode == 0, 'MEM512 command failed; inspect saved green log'
        return result.stdout
    directory = Path(__file__).parent
    for source,target in ((directory.parent/'urma_bandwidth/remote_run.py','mesh16_helpers.py'),
                          (directory/'controller.py','controller.py'),(directory/'remote.py','remote.py')):
        call([scp,*OPTIONS,str(source),HOST+':'+ROOT+'/'+target])
    deps='/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79'
    shell=('source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null && '
           f'export LD_LIBRARY_PATH={deps}/runtime-install/lib:{deps}/runtime-install/lib64:{ROOT}/dispatch-build:$LD_LIBRARY_PATH && '
           +shlex.join(['python3',ROOT+'/remote.py',str(attempt)]))
    receipt=json.loads(call([ssh,*OPTIONS,HOST,shlex.join(['bash','-lc',shell])],1250))
    assert receipt['baseline_revision'] == stage.REVISION and len(receipt['results']) == 2
    folder=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\mem-bandwidth')/f'mesh16-5a53ef3-tokens512-attempt{attempt}'
    folder.mkdir(parents=True,exist_ok=True)
    for row in receipt['results']:
        target=folder/f'{row["path"]}-tokens512.last.trace.json'
        partial=target.with_suffix('.part')
        call([scp,*OPTIONS,HOST+':'+row['trace'],str(partial)])
        assert hashlib.sha256(partial.read_bytes()).hexdigest() == row['trace_sha256']
        partial.replace(target)
        row['trace_verified']=True
    receipt['local_trace_directory']=str(folder)
    (folder/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(receipt))

if __name__ == '__main__': main()
