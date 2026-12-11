"""Build the diagnostic three-SGE candidate, run one BS512 batch, and collect its doorbell breakdown."""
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
    assert args['host']=='root@90.90.93.79'
    bs=args['bs'];percent=args.get('rdma_percent',0 if bs==32 else 32.5)
    assert args['revision']=='08c82ae4d05665f3e7610602670b92c57fab6cb4'
    assert (bs,percent,args.get('attempt',1))==(512,32.5,1)
    args['doorbell_profile']=True
    assert 'post_reboot' not in args
    log_prefix='ep16-bs512-3sge79-first-doorbell-profile-capture-attempt1'
    assert args['rootinfo']=='/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json'
    for key in ('clock_source','clock_install'):
        assert isinstance(args[key],str) and args[key].startswith('/root/ubx-') and '..' not in Path(args[key]).parts
    with tempfile.TemporaryDirectory(prefix='ep16-doorbell-profile79-',dir=Path.cwd(),ignore_cleanup_errors=True) as tmp:
        stage_args=Path(tmp)/'stage.json'
        stage_args.write_text(json.dumps({'host':args['host'],'revision':args['revision'],
            'clock_source':args['clock_source'],'clock_install':args['clock_install'],'qualification':'',
            'tail_diagnostics':True}))
        staged=subprocess.run([sys.executable,str(Path(__file__).with_name('stage.py')),'--args-file',str(stage_args)],
                              capture_output=True,timeout=1800)
    Path(log_prefix+'-stage.green.log').write_bytes(staged.stdout+staged.stderr)
    assert staged.returncode==0,'diagnostic candidate build failed; inspect saved stage evidence before another action'
    staged_result=json.loads(staged.stdout)
    assert staged_result['revision']==args['revision']
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
    assert ssh and scp
    options=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']
    root='/root/ubx-ep16-urma-'+args['revision'][:12]
    setup='set -e\nfor candidate in /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do\n if [ -f "$candidate" ]; then source "$candidate" >/dev/null 2>&1; break; fi\ndone\n'
    runtime='/root/ubx-ep16-urma-904079d14f44/runtime-install'
    setup+='export LD_LIBRARY_PATH='+shlex.quote(runtime+'/lib:'+runtime+'/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"\n'
    setup+='exec '+shlex.join(['python3','-',json.dumps(args,separators=(',',':'))])+'\n'
    run=subprocess.run([ssh,*options,args['host'],shlex.join(['bash','-lc',setup])],
        input=Path(__file__).with_name('bs32_3sge79_remote.py').read_bytes(),capture_output=True,timeout=650)
    Path(log_prefix+'-run.green.log').write_bytes(run.stdout+run.stderr)

    # Export raw captures even if the hardware validation failed; this never relaunches a worker.
    import ast
    module=ast.parse(Path(__file__).with_name('bs32_3sge79_remote.py').read_text())
    analyze=next(node for node in module.body if isinstance(node,ast.FunctionDef) and node.name=='analyze_first_doorbell')
    analyze_source=ast.get_source_segment(Path(__file__).with_name('bs32_3sge79_remote.py').read_text(),analyze)
    payload='import statistics\n'+analyze_source+'\n'+Path(__file__).with_name('source_gap_capture_export_remote.py').read_text()
    exported=subprocess.run([ssh,*options,args['host'],shlex.join(['python3','-',json.dumps(args,separators=(',',':'))])],
        input=payload.encode(),capture_output=True,timeout=120)
    Path(log_prefix+'-captured.green.log').write_bytes(exported.stdout+exported.stderr)
    captures=json.loads(exported.stdout) if exported.returncode==0 else {'error':'saved capture export failed'}
    destination=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\server79')/args['revision'][:7]
    destination.mkdir(parents=True,exist_ok=True)
    for capture in captures.get('captures',[]):
        for key in ('trace','breakdown'):
            if key not in capture:continue
            target=destination/Path(capture[key]).name
            assert not target.exists(),'captured destination exists; inspect effects before retry'
            copied=subprocess.run([scp,*options,args['host']+':'+capture[key],str(target)],capture_output=True,timeout=180)
            assert copied.returncode==0 and hashlib.sha256(target.read_bytes()).hexdigest()==capture[key+'_sha256']
            capture['local_'+key]=str(target)
    (destination/'source-gap-capture-receipt.json').write_text(json.dumps(captures,indent=2))
    if run.returncode:
        try:
            row=json.loads(run.stdout);detail={key:row.get(key) for key in ('phase','error','verified_rounds_per_rank','worker_errors','worker_error_patterns','coordinator_errors','invalid_round_records','idle_prechecks')}
        except (ValueError,KeyError):detail={'remote_stderr':run.stderr.decode(errors='replace')[-1800:]}
        detail['saved_captures']=[{key:capture.get(key) for key in ('round','captured_ranks','events_complete','event_dropped','local_trace','analysis_error')} for capture in captures.get('captures',[])]
        for capture in captures.get('captures',[]):
            if 'analysis' in capture:
                analysis=capture['analysis'];detail['capture_analysis']=dict(round=capture['round'],first=analysis['first'],gap_us=analysis['gap_us'],
                    stages=[dict(name=e['name'],duration_us=e['duration_us']) for e in analysis['first_core_stages']]);break
        raise RuntimeError('BS'+str(bs)+' test failed; '+json.dumps(detail,separators=(',',':')))
    row=json.loads(run.stdout);assert row['test_passed'] and row['bs']==bs and row['rdma_percent']==percent
    row['build_reused']=bool(staged_result.get('reused'))
    row['raw_capture_receipt']=str(destination/'source-gap-capture-receipt.json')
    label='bs512-full-nda32p5-urma-first-doorbell-profile-capture-1'
    assert row['trace'].startswith(root+'/'+label+'/') and row['trace'].endswith('/dispatch.last.trace.json')
    destination=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\server79')/args['revision'][:7]
    destination.mkdir(parents=True,exist_ok=True)
    trace=destination/'bs512-urma-nda32p5-first-doorbell-profile-capture-1.last.trace.json'
    assert not trace.exists(),'destination exists; inspect prior effects before replay'
    copied=subprocess.run([scp,*options,args['host']+':'+row['trace'],str(trace)],capture_output=True,timeout=180)
    Path(log_prefix+'-copy.green.log').write_bytes(copied.stdout+copied.stderr)
    assert copied.returncode==0 and hashlib.sha256(trace.read_bytes()).hexdigest()==row['trace_sha256']
    breakdown=destination/'bs512-urma-nda32p5-first-doorbell-profile-capture-1.breakdown.json'
    copied=subprocess.run([scp,*options,args['host']+':'+root+'/'+label+'/first-doorbell-breakdown.json',str(breakdown)],capture_output=True,timeout=60)
    assert copied.returncode==0 and hashlib.sha256(breakdown.read_bytes()).hexdigest()==row['breakdown_sha256']
    row.update(trace_saved_on_green=True,local_trace=str(trace),local_breakdown=str(breakdown));row.pop('trace')
    (destination/'bs512-urma-nda32p5-first-doorbell-profile-capture-1.receipt.json').write_text(json.dumps(row))
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<16000
    print(output)


if __name__=='__main__':main()
