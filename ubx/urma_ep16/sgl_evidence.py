"""Read compact per-rank SGE probe errors from one retained hardware attempt."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import collections,json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);attempt=int(sys.argv[2]);out=root/('sgl-probe-attempt'+str(attempt))
patterns=collections.Counter();tails=[]
for rank in range(16):
    p=out/('rank'+str(rank)+'.log')
    lines=p.read_text(errors='replace').splitlines() if p.is_file() else []
    selected=[line for line in lines if re.search(r'error|failed|mismatch|timeout|invalid|not found|cannot|probe CQ|PASS',line,re.I)]
    last=selected[-1] if selected else (lines[-1] if lines else 'empty')
    last=re.sub(r'[\x00-\x1f\x7f]',' ',last)[-120:]
    patterns[last]+=1
    tails.append([rank,last])
p=out/'rank8.log';extra=p.read_text(errors='replace').splitlines()[-8:] if p.is_file() else []
print(json.dumps({'attempt':attempt,'ranks':tails,'rank8_tail':[re.sub(r'[\x00-\x1f\x7f]',' ',s)[-140:] for s in extra]},separators=(',',':')))
'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
    rev=args['revision'];assert re.fullmatch('[a-f0-9]{40}',rev)
    host=args['host'];assert host in ('root@90.90.93.184','root@90.90.93.84')
    attempt=int(args.get('attempt',1));assert 1<=attempt<=99
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
    command=shlex.join(['python3','-','/root/ubx-ep16-urma-'+rev[:12],str(attempt)])
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,command],input=REMOTE.encode(),capture_output=True,timeout=60)
    Path('urma-ep16-sgl-evidence.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'read SGE evidence failed'
    assert len(result.stdout)<3500,'SGE evidence exceeds compact result limit'
    print(result.stdout.decode().strip())
if __name__=='__main__':main()
