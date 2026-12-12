"""Run one profiled BS512 batch; an explicit retained retry checks the saved init failure and reuses the build."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

REVISION='d03723be4fa8170e21ccb8d43aa151b9c20718ea'
HOST='root@90.90.93.79'
TASK='ep16-server79-bs512-vector-prefilter-quiet0'
LABEL='bs512-full-nda32p5-urma-vector-prefilter-quiet0-1'
OPTIONS=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']


def emit(row):
    output=json.dumps(row,separators=(',',':'),ensure_ascii=True)
    assert len(output.encode())<9000,'compact result exceeds local budget'
    envelope=dict(protocol='cross-zone/v3',type='RESULT',event_id='green-'+'0'*64,
        task_id=TASK,iteration=2,status='PASS',execution=dict(status='EXITED',exit_code=0),
        summary='Direct EXEC (no AI review):\n'+output)
    assert len(('CROSS_ZONE\n'+json.dumps(envelope,separators=(',',':'))).encode())<30000
    print(output)


def main():
    global LABEL
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['host']==HOST and config['revision']==REVISION
    assert (config['bs'],config['rdma_percent'],config['attempt'])==(512,32.5,1)
    post_reboot=config.get('post_reboot',False)
    assert type(post_reboot) is bool
    retained_retry=config.pop('retained_retry',False)
    assert type(retained_retry) is bool
    assert not post_reboot or retained_retry
    post_reboot_repeat=config.pop('post_reboot_repeat',False)
    assert type(post_reboot_repeat) is bool
    assert not post_reboot_repeat or post_reboot
    post_reboot_tag='post-reboot7-'+('2' if post_reboot_repeat else '1')
    if post_reboot:
        assert config['expected_boot_id']!='a6731042-b330-4ead-a770-335b5f752a33'
    if retained_retry:
        LABEL=('bs512-full-nda32p5-urma-vector-prefilter-quiet0-'+post_reboot_tag if post_reboot else
               'bs512-full-nda32p5-urma-vector-prefilter-quiet0-2')
        config['case_label']=LABEL
    artifact_stem='bs512-urma-nda32p5-vector-prefilter-quiet0-'+(post_reboot_tag if post_reboot else '2' if retained_retry else '1')
    config['doorbell_profile']=True
    root='/root/ubx-ep16-urma-'+REVISION[:12]
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
    assert ssh and scp
    here=Path(__file__).resolve().parent
    # Bridge may run entries in the shared session cwd; only this task-owned child is an execution marker.
    work=Path.cwd()/(TASK+('-'+post_reboot_tag if post_reboot else '-retained-retry' if retained_retry else '-2'))
    assert not work.exists(),'this task execution was already attempted; inspect its saved effects'
    work.mkdir();os.chdir(work)
    if retained_retry:
        # remote79 verifies retained revision, complete build, prior init failure and fresh case.
        built=dict(revision=REVISION,reused=True)
    else:
        stage_args=work/'stage-args.json'
        assert not stage_args.exists(),'this execution directory was already attempted'
        stage_args.write_text(json.dumps(dict(host=HOST,revision=REVISION,qualification='',
            clock_source=config['clock_source'],clock_install=config['clock_install'],tail_diagnostics=True)))
        staged=subprocess.run([sys.executable,str(here.parent/'shared24/stage.py'),'--args-file',str(stage_args)],
            capture_output=True,timeout=2200)
        Path('build.green.log').write_bytes(staged.stdout+staged.stderr)
        if staged.returncode:
            query="""import json,pathlib,re,sys
p=pathlib.Path(sys.argv[1]);s=p/'build-status.txt';l=p/'build.log'
lines=l.read_text(errors='replace').splitlines() if l.exists() else []
e=[x.strip()[:220] for x in lines if re.search(r'error:|fatal error|undefined reference|CMake Error|overflow|failed',x,re.I)]
print(json.dumps(dict(build_status=s.read_text().strip() if s.exists() else None,errors=e[:8])))
"""
            read=subprocess.run([ssh,*OPTIONS,HOST,shlex.join(['python3','-c',query,root])],capture_output=True,timeout=30)
            Path('build-status.green.log').write_bytes(read.stdout+read.stderr)
            detail=json.loads(read.stdout) if read.returncode==0 else dict(status_read_exit=read.returncode)
            emit(dict(host=HOST,revision=REVISION,phase='build',test_passed=False,npu_work_launched=False,
                      build_exit=staged.returncode,detail=detail,green_log='build.green.log',stop_after_failure=True))
            return 10
        built=json.loads(staged.stdout)
        assert built['revision']==REVISION
        resource=here.parent.parent/'urma_bandwidth/release_devices79_compatible.py'
        copied=subprocess.run([scp,*OPTIONS,str(resource),HOST+':'+root+'/read-pressure-release.py'],capture_output=True,timeout=60)
        Path('release-upload.green.log').write_bytes(copied.stdout+copied.stderr)
        assert copied.returncode==0,'resource helper upload failed; no test launched'
    setup='set -e\nfor candidate in /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do\n if [ -f "$candidate" ]; then source "$candidate" >/dev/null 2>&1; break; fi\ndone\n'
    setup+='export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"\n'
    setup+='exec '+shlex.join(['python3','-',json.dumps(config,separators=(',',':'))])+'\n'
    run=subprocess.run([ssh,*OPTIONS,HOST,shlex.join(['bash','-lc',setup])],
        input=(here/'remote79.py').read_bytes(),capture_output=True,timeout=1250)
    Path('run.green.log').write_bytes(run.stdout+run.stderr)
    try:row=json.loads(run.stdout)
    except ValueError:
        emit(dict(host=HOST,revision=REVISION,phase='run',test_passed=False,exit_code=run.returncode,
            error=run.stderr.decode(errors='replace')[-900:],green_log='run.green.log',stop_after_failure=True))
        return 10
    keys=('host','revision','bs','ep_size','test_passed','boot_id','post_reboot','phase','error','warmup','measured',
        'rdma_percent','nda_stage_tokens','nda_provider_selection_log_count','verified_rounds_per_rank',
        'worker_errors','coordinator_errors','invalid_round_records','evidence','provenance','fixed_wait_seconds',
        'rank_mean_us','round_rank_max_mean_us','round_rank_max_p95_us','trace_sha256','event_count',
        'route_sha256','clock_aligned','round_end_barrier','stage_details_enabled','profile_mode','clock_model_count',
        'queues_per_rank','analysis_complete','first_doorbell_analysis','resource_prechecks',
        'trace_milestones','read_pressure_analysis','urma_quiet_us')
    selected={key:row[key] for key in keys if key in row}
    selected['occupancy_clean']={phase:observation['clean'] for phase,observation in row.get('occupancy_observations',{}).items()}
    selected['build_reused']=bool(built.get('reused'))
    if run.returncode or not row.get('test_passed'):
        selected.update(stop_after_failure=True,additional_analysis=False,retry=False)
        emit(selected);return 10
    assert row['verified_rounds_per_rank']==[60]*16 and row['queues_per_rank']==24
    destination=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\server79')/REVISION[:7]
    destination.mkdir(parents=True,exist_ok=True)
    artifacts={}
    for source,name,key in ((row['trace'],artifact_stem+'.last.trace.json','trace_sha256'),
        (root+'/'+LABEL+'/first-doorbell-breakdown.json',artifact_stem+'.breakdown.json','breakdown_sha256')):
        assert source.startswith(root+'/'+LABEL+'/')
        target=destination/name
        assert not target.exists(),'artifact exists; do not repeat or overwrite'
        copied=subprocess.run([scp,*OPTIONS,HOST+':'+source,str(target)],capture_output=True,timeout=180)
        Path(key+'-copy.green.log').write_bytes(copied.stdout+copied.stderr)
        assert copied.returncode==0 and hashlib.sha256(target.read_bytes()).hexdigest()==row[key]
        artifacts[key]=str(target)
    target=destination/(artifact_stem+'.summary.json')
    assert not target.exists()
    copied=subprocess.run([scp,*OPTIONS,HOST+':'+root+'/'+LABEL+'/summary.json',str(target)],capture_output=True,timeout=60)
    assert copied.returncode==0
    selected.update(trace_saved_on_green=True,local_trace=artifacts['trace_sha256'],local_breakdown=artifacts['breakdown_sha256'],local_summary=str(target))
    (destination/(artifact_stem+'.receipt.json')).write_text(json.dumps(row))
    emit(selected);return 0


if __name__=='__main__':
    try:code=main()
    except Exception as error:
        emit(dict(host=HOST,revision=REVISION,phase='entry',test_passed=False,error=type(error).__name__+': '+str(error)[:700],
                  stop_after_failure=True,green_log_directory=str(Path.cwd())))
        code=10
    raise SystemExit(code)
