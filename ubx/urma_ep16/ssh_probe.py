"""Verify SSH reachability to a requested EP16 hardware host from green."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    host=args.get('host','root@90.90.93.184');assert host=='root@90.90.93.184'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    command=['hostname','&&','id','-u']
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,'hostname; id -u'],capture_output=True,timeout=30)
    Path('urma-ep16-ssh-184.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode: raise RuntimeError('SSH probe failed; evidence retained in urma-ep16-ssh-184.green.log')
    print(json.dumps({'host':host,'reachable':True,'output':result.stdout.decode(errors='replace').strip()},separators=(',',':')))

if __name__=='__main__':main()
