"""Prepare server79's task-local CLOS RootInfo and inspect retained qualification; never run kernels."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    host=args['host'];assert host=='root@90.90.93.79'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
        shlex.join(['python3','-'])],input=Path(__file__).with_name('prepare79_remote.py').read_bytes(),capture_output=True,timeout=190)
    Path('ep16-prepare79.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'server79 topology preparation failed; inspect retained green log'
    text=json.dumps(json.loads(result.stdout),separators=(',',':'));assert len(text.encode())<6500
    print(text)


if __name__=='__main__':main()
