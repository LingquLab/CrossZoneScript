"""Verify SSH reachability to a requested EP16 hardware host from green."""
import argparse,contextlib,io,json,os,shlex,shutil,subprocess
from pathlib import Path

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    host=args.get('host','root@90.90.93.184');assert host in ('root@90.90.93.184','root@90.90.93.84','root@90.90.93.188')
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,'hostname; id -u'],capture_output=True,timeout=30)
    Path('urma-ep16-ssh-'+host.rsplit('.',1)[1]+'.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:
        print(json.dumps({'host':host,'reachable':False,'exit_code':result.returncode,'error':result.stderr.decode(errors='replace').strip()[:400]},separators=(',',':')))
        raise SystemExit(1)
    row={'host':host,'reachable':True,'output':result.stdout.decode(errors='replace').strip()}
    if args.get('occupancy'):
        import occupancy
        captured=io.StringIO()
        with contextlib.redirect_stdout(captured):occupancy.main()
        status=json.loads(captured.getvalue())
        row['occupancy']=status
    text=json.dumps(row,separators=(',',':'));assert len(text.encode())<3500
    print(text)

if __name__=='__main__':main()
