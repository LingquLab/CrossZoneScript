"""Read first-two-round EP16 boundary evidence from the requested candidate, without replaying tests."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];assert re.fullmatch('[a-f0-9]{40}',revision)
    host=args['host'];assert host in ('root@90.90.93.188','root@90.90.93.184','root@90.90.93.84','root@90.90.93.79')
    attempt=int(args.get('attempt',1));assert 1<=attempt<=99
    assert float(args.get('percent',32.5))==32.5
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    root='/root/ubx-ep16-urma-'+revision[:12];label=f'bs512-full-nda32p5-urma-{attempt}'
    script=Path(__file__).with_name('prefix_boundaries_remote.py').read_bytes()
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
        shlex.join(['python3','-',root,label])],input=script,capture_output=True,timeout=120)
    Path('ep16-prefix-boundaries.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'read retained prefix boundaries failed; see saved green log'
    output=json.dumps(json.loads(result.stdout),separators=(',',':'));assert len(output.encode())<6500
    print(output)

if __name__=='__main__':main()
