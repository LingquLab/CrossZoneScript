"""Execute one built candidate batch and verify its final trace downloaded to green."""
import argparse,hashlib,json,os,re,shlex,shutil,subprocess
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 percent=float(args.get('percent',32.5));assert percent in (0.0,32.5)
 tag='32p5' if percent==32.5 else '0'
 revision=args['revision'];attempt=int(args.get('attempt',1));assert re.fullmatch('[a-f0-9]{40}',revision)
 root='/root/ubx-ep16-urma-'+revision[:12];host=args.get('host','root@90.90.93.188')
 assert host in ('root@90.90.93.188','root@90.90.93.84','root@90.90.93.184','root@90.90.93.79')
 target84=host.endswith('.84');target184=host.endswith('.184');suffix='-'+host.rsplit('.',1)[1] if host!='root@90.90.93.188' else ''
 options=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=4']
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh');scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
 if percent==0:suffix+='-nda0'
 log=Path(f'urma-ep16-bs512-{revision[:7]}{suffix}-{attempt}.green.log')
 config={k:args[k] for k in ('qualification','rootinfo','clock_install','clock_artifacts','skip_qualification','percent','tail_diagnostics','nics','route_layout','nda_late_observe','kernel_reference_root') if k in args}
 config['host']=host
 remote=('set -e\nfor candidate in /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh; do\n if [ -f "$candidate" ]; then source "$candidate" >/dev/null 2>&1; break; fi\ndone\n'
  'export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"\n'
  'exec '+shlex.join(['python3','-',root,revision,str(attempt),json.dumps(config)])+'\n')
 # Send the runner as stdin to Python after the shell setup, without nested shell interpolation.
 script=Path(__file__).with_name('run_remote.py').read_bytes().replace(b'\r\n',b'\n')
 command=['bash','-lc',remote]
 result=subprocess.run([ssh,*options,host,shlex.join(command)],input=script,capture_output=True,timeout=650)
 log.write_bytes(result.stdout+result.stderr)
 if result.returncode:raise RuntimeError('test failed; saved green log '+str(log))
 row=json.loads(result.stdout);assert row['passed'] and row['revision']==revision
 destination=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')
 if host!='root@90.90.93.188':destination=destination/('server'+host.rsplit('.',1)[1])
 destination=destination/revision[:7];destination.mkdir(parents=True,exist_ok=True)
 target=destination/f'bs512-urma-nda{tag}-attempt{attempt}.last.trace.json';partial=target.with_suffix('.part')
 assert row['trace'].startswith(root+'/') and row['trace'].endswith('/dispatch.last.trace.json')
 with log.open('ab') as out:subprocess.run([scp,*options,host+':'+row['trace'],str(partial)],stdout=out,stderr=out,check=True,timeout=180)
 data=partial.read_bytes();assert hashlib.sha256(data).hexdigest()==row['trace_sha256'];partial.replace(target)
 row.update(local_trace=str(target),trace_bytes=len(data),trace_verified=True);row.pop('trace')
 receipt=destination/f'bs512-urma-nda{tag}-attempt{attempt}-receipt.json';receipt.write_text(json.dumps(row),encoding='utf-8')
 print(json.dumps(row,separators=(',',':')))
if __name__=='__main__':main()
