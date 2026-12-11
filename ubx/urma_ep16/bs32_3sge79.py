"""Build/reuse the pinned three-SGE candidate and run only BS32 on server79."""
import argparse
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
    assert args['host']=='root@90.90.93.79' and args['bs']==32
    assert args['revision']=='904079d14f44ad990b995f453849021d4f528d25'
    attempt=args.get('attempt',1);assert type(attempt) is int and attempt in (1,2)
    log_prefix='ep16-bs32-3sge79-attempt'+str(attempt)
    assert args['rootinfo']=='/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json'
    for key in ('clock_source','clock_install'):
        assert isinstance(args[key],str) and args[key].startswith('/root/ubx-') and '..' not in Path(args[key]).parts
    with tempfile.TemporaryDirectory(prefix='ep16-bs32-3sge79-',dir=Path.cwd(),ignore_cleanup_errors=True) as tmp:
        stage_args=Path(tmp)/'stage.json'
        stage_args.write_text(json.dumps({'host':args['host'],'revision':args['revision'],
            'clock_source':args['clock_source'],'clock_install':args['clock_install'],'qualification':'',
            'tail_diagnostics':True}))
        staged=subprocess.run([sys.executable,str(Path(__file__).with_name('stage.py')),'--args-file',str(stage_args)],
                              capture_output=True,timeout=1800)
    Path(log_prefix+'-stage.green.log').write_bytes(staged.stdout+staged.stderr)
    assert staged.returncode==0,'BS32 candidate build failed; inspect saved stage evidence before another action'
    staged_result=json.loads(staged.stdout)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
    assert ssh and scp
    options=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']
    root='/root/ubx-ep16-urma-'+args['revision'][:12]
    setup='set -e\nfor candidate in /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do\n if [ -f "$candidate" ]; then source "$candidate" >/dev/null 2>&1; break; fi\ndone\n'
    setup+='export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"\n'
    setup+='exec '+shlex.join(['python3','-',json.dumps(args,separators=(',',':'))])+'\n'
    run=subprocess.run([ssh,*options,args['host'],shlex.join(['bash','-lc',setup])],
        input=Path(__file__).with_name('bs32_3sge79_remote.py').read_bytes(),capture_output=True,timeout=650)
    Path(log_prefix+'-run.green.log').write_bytes(run.stdout+run.stderr)
    if run.returncode:
        try:
            row=json.loads(run.stdout);detail={key:row.get(key) for key in ('phase','error','verified_rounds_per_rank','worker_errors','idle_prechecks')}
        except (ValueError,KeyError):detail={'remote_stderr':run.stderr.decode(errors='replace')[-1800:]}
        raise RuntimeError('BS32 test failed; '+json.dumps(detail,separators=(',',':')))
    row=json.loads(run.stdout);assert row['test_passed'] and row['bs']==32 and row['rdma_percent']==0
    row['build_reused']=bool(staged_result.get('reused'))
    assert row['trace'].startswith(root+'/bs32-full-nda0-urma-'+str(attempt)+'/') and row['trace'].endswith('/dispatch.last.trace.json')
    destination=Path(log_prefix+'-results');destination.mkdir(exist_ok=True)
    trace=destination/'dispatch.last.trace.json'
    copied=subprocess.run([scp,*options,args['host']+':'+row['trace'],str(trace)],capture_output=True,timeout=180)
    Path(log_prefix+'-copy.green.log').write_bytes(copied.stdout+copied.stderr)
    assert copied.returncode==0 and hashlib.sha256(trace.read_bytes()).hexdigest()==row['trace_sha256']
    row['trace_saved_on_green']=True;row.pop('trace')
    (destination/'receipt.json').write_text(json.dumps(row))
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<16000
    print(output)


if __name__=='__main__':main()
