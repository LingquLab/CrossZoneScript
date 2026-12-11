"""Stage the frozen baseline through green and test BS512 on server79 once."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['bs']==512 and args['revision']=='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
    attempt=args.get('attempt',1);assert type(attempt) is int and attempt in (1,2,3)
    prefix='ep16-baseline79-bs512-attempt'+str(attempt)
    for key in ('clock_source','clock_install'):
        assert isinstance(args[key],str) and args[key].startswith('/root/ubx-') and '..' not in Path(args[key]).parts
    helpers=Path(__file__).parent.parent/'urma_ep16'
    with tempfile.TemporaryDirectory(prefix='ep16-baseline79-',dir=Path.cwd(),ignore_cleanup_errors=True) as tmp:
        path=Path(tmp)/'stage.json';path.write_text(json.dumps({**args,'qualification':''}))
        stage=subprocess.run([sys.executable,str(helpers/'stage.py'),'--args-file',str(path)],capture_output=True,timeout=1900)
    Path(prefix+'-stage.green.log').write_bytes(stage.stdout+stage.stderr)
    assert stage.returncode==0,'baseline build failed; inspect saved stage state before retry'
    staged=json.loads(stage.stdout)
    # Reuse only the generic occupancy functions; the baseline runner and binaries
    # remain bound to ccfe746 rather than the three-SGE candidate.
    support=(helpers/'bs32_3sge79_remote.py').read_text()
    payload='support={"__name__":"baseline_occupancy_support"}\nexec('+repr(support)+',support)\nidle=support["idle"]\nobserve=support["observe"]\n'
    payload+=Path(__file__).with_name('baseline79_bs512_remote.py').read_text();ast.parse(payload)
    root='/root/ubx-ep16-urma-'+args['revision'][:12]
    setup='set -e\nsource /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1\n'
    setup+='export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"\n'
    setup+='exec '+shlex.join(['python3','-',json.dumps(args,separators=(',',':'))])+'\n'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
    assert ssh and scp
    options=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']
    run=subprocess.run([ssh,*options,args['host'],shlex.join(['bash','-lc',setup])],input=payload.encode(),capture_output=True,timeout=650)
    Path(prefix+'-run.green.log').write_bytes(run.stdout+run.stderr)
    if run.returncode:
        try:
            row=json.loads(run.stdout);detail={key:row.get(key) for key in ('phase','error','verified_rounds_per_rank','invalid_round_records','worker_errors')}
        except (ValueError,KeyError):detail={'remote_stderr':run.stderr.decode(errors='replace')[-1800:]}
        raise RuntimeError('baseline BS512 failed; '+json.dumps(detail,separators=(',',':')))
    row=json.loads(run.stdout);assert row['test_passed'] and row['revision']==args['revision']
    assert row['trace'].startswith(root+'/bs512-full-rdma31.5-server79-'+str(attempt)+'/') and row['trace'].endswith('/dispatch.last.trace.json')
    destination=Path(prefix+'-results');destination.mkdir(exist_ok=True)
    trace=destination/'dispatch.last.trace.json'
    copy=subprocess.run([scp,*options,args['host']+':'+row['trace'],str(trace)],capture_output=True,timeout=180)
    Path(prefix+'-copy.green.log').write_bytes(copy.stdout+copy.stderr)
    assert copy.returncode==0 and hashlib.sha256(trace.read_bytes()).hexdigest()==row['trace_sha256']
    row.pop('trace');row.update(trace_saved_on_green=True,build_reused=bool(staged.get('reused')))
    (destination/'receipt.json').write_text(json.dumps(row))
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<16000
    print(output)


if __name__=='__main__':main()
