"""Export a common verified round's core-only trace from retained records; never launch an operator."""
import argparse,hashlib,json,os,re,shlex,shutil,subprocess
from pathlib import Path


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    host=args['host'];assert host=='root@90.90.93.79'
    revision=args['revision'];assert re.fullmatch('[a-f0-9]{40}',revision)
    attempt=int(args.get('attempt',1));assert 1<=attempt<=99
    root='/root/ubx-ep16-urma-'+revision[:12];label=f'bs512-full-nda32p5-urma-{attempt}'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
    options=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']
    result=subprocess.run([ssh,*options,host,shlex.join(['python3','-',root,label])],
        input=Path(__file__).with_name('retained_core_trace_remote.py').read_bytes(),capture_output=True,timeout=60)
    Path('ep16-retained-core-trace.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'retained trace export failed; inspect green log'
    row=json.loads(result.stdout)
    if row['available']:
        trace=row.pop('trace');assert trace.startswith(root+'/') and trace.endswith('.core-overview.trace.json')
        destination=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/'server79'/revision[:7]
        destination.mkdir(parents=True,exist_ok=True)
        target=destination/f'bs512-nda32p5-attempt{attempt}-round{row["round"]}.core-overview.trace.json'
        partial=target.with_suffix('.part')
        result=subprocess.run([scp,*options,host+':'+trace,str(partial)],capture_output=True,timeout=60)
        assert result.returncode==0,'copy retained trace failed'
        content=partial.read_bytes();assert hashlib.sha256(content).hexdigest()==row['trace_sha256']
        partial.replace(target);row.update(local_trace=str(target),trace_bytes=len(content),trace_verified=True)
    text=json.dumps(row,separators=(',',':'));assert len(text.encode())<3500
    print(text)


if __name__=='__main__':main()
