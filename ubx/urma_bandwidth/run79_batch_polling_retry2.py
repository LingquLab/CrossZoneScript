"""Resume unlaunched batched flag-read tests after a verified preflight occupancy race; preserve attempt-one evidence."""
import argparse,ast,hashlib,json,os,shlex,shutil,subprocess,sys
from pathlib import Path
REVISION='10a77105f000cd32491b01d8c9e038b69438ada6'
TASK='ep16-server79-urma-send-bs512-polling-batch15'
HOST='root@90.90.93.79'
OPTIONS=['-o','BatchMode=yes','-o','ConnectTimeout=8','-o','StrictHostKeyChecking=yes']
TRACE=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\server79\2a342af\bs512-urma-nda32p5-shared24-self-direct-post-reboot6-1.last.trace.json')

def emit(row):
    out=json.dumps(row,separators=(',',':'),ensure_ascii=True)
    envelope=dict(protocol='cross-zone/v3',type='RESULT',task_id=TASK,iteration=2,event_id='green-'+'0'*64,
        status='PASS',execution=dict(exit_code=0,status='EXITED'),summary='Direct EXEC (no AI review):\n'+out)
    assert len(out.encode())<11000 and len(json.dumps(envelope).encode())<30000
    print(out)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text());assert args==dict(host=HOST,revision=REVISION)
    here=Path(__file__).resolve().parent
    data=TRACE.read_bytes();assert hashlib.sha256(data).hexdigest()=='e2387182eaf791879555bf8d85de9e15059c900addcc8221d76104fcd1c40267'
    counts=json.loads((here/'bs512_2a342af_counts.json').read_text())
    seen=set()
    for e in json.loads(data)['traceEvents']:
        if e.get('ph')=='X' and e['name']=='urma_doorbell':
            rank,core=int(e['pid']),int(e['tid']);assert (rank,core) not in seen
            seen.add((rank,core));assert sum(counts[rank][core])==e['args']['token']
    assert seen=={(r,c) for r in range(16) for c in range(24)}
    assert sum(sum(sum(p) for p in row) for row in counts)*3808==182540288
    work=Path.cwd()/(TASK+'-2');assert not work.exists(),'execution already attempted; inspect saved effects'
    work.mkdir()
    base=here.parent/'urma_ep16/shared24'
    (work/'stage.py').write_bytes((base/'stage.py').read_bytes());(work/'build.sh').write_bytes((here/'build_bs512_replay.sh').read_bytes())
    stageargs=work/'stage-args.json';stageargs.write_text(json.dumps(dict(host=HOST,revision=REVISION,runtime_only=True,qualification='')))
    stage=subprocess.run([sys.executable,str(work/'stage.py'),'--args-file',str(stageargs)],cwd=work,capture_output=True,timeout=2200)
    (work/'stage.stdout.log').write_bytes(stage.stdout);(work/'stage.stderr.log').write_bytes(stage.stderr)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
    assert ssh and scp
    root='/root/ubx-ep16-urma-'+REVISION[:12]
    if stage.returncode:
        script='import pathlib,json; p=pathlib.Path('+repr(root)+'); l=p/"build.log"; lines=l.read_text(errors="replace").splitlines() if l.is_file() else []; print(json.dumps(dict(status=(p/"build-status.txt").read_text() if (p/"build-status.txt").is_file() else None,errors=[x[:240] for x in lines if "error:" in x or "CMake Error" in x][-8:])))'
        probe=subprocess.run([ssh,*OPTIONS,HOST,shlex.join(['python3','-c',script])],capture_output=True,timeout=30)
        detail=json.loads(probe.stdout) if probe.returncode==0 else dict(status_read_exit=probe.returncode)
        emit(dict(host=HOST,revision=REVISION,test_passed=False,npu_work_launched=False,phase='build',detail=detail,stop_after_failure=True));return 10
    built=json.loads(stage.stdout);assert built['revision']==REVISION
    resource=root+'/benchmark-release-devices.py'
    for local,remote in ((here/'bs512_2a342af_counts.json',root+'/benchmark-workload.json'),(here/'release_devices79_compatible.py',resource)):
        copied=subprocess.run([scp,*OPTIONS,str(local),HOST+':'+remote],capture_output=True,timeout=60)
        assert copied.returncode==0,'benchmark input upload failed'
    destination=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\server79\urma-send-benchmark')/REVISION[:7]
    destination.mkdir(parents=True,exist_ok=True)
    cases=[]
    for batch in (9,22):
        remoteargs=dict(args,resource_script=resource,batch_packets=batch)
        setup='set -e\nsource /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1\n'
        setup+='export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64')+':"${LD_LIBRARY_PATH:-}"\n'
        setup+='exec '+shlex.join(['python3','-',json.dumps(remoteargs,separators=(',',':'))])+'\n'
        run=subprocess.run([ssh,*OPTIONS,HOST,shlex.join(['bash','-lc',setup])],input=(here/'remote79_batch_polling_retry2.py').read_bytes(),capture_output=True,timeout=1250)
        (work/('batch'+str(batch)+'.stdout.log')).write_bytes(run.stdout)
        (work/('batch'+str(batch)+'.stderr.log')).write_bytes(run.stderr)
        try:row=json.loads(run.stdout)
        except ValueError:
            row=dict(host=HOST,revision=REVISION,batch_packets=batch,test_passed=False,phase='remote entry',exit_code=run.returncode,
                error=run.stderr.decode(errors='replace')[-700:],stop_after_failure=True)
        if run.returncode or not row.get('test_passed'):
            row['previous_cases_passed']=[case['batch_packets'] for case in cases];emit(row);return 10
        artifacts={}
        for filename in ('summary.json','config.json'):
            target=destination/('bs512-polling-batch15-'+str(batch)+'-2a342af-2.'+filename);assert not target.exists()
            copy=subprocess.run([scp,*OPTIONS,HOST+':'+row['evidence']+'/'+filename,str(target)],capture_output=True,timeout=60)
            assert copy.returncode==0
            artifacts[filename]=str(target)
            if filename=='summary.json':assert hashlib.sha256(target.read_bytes()).hexdigest()==row['summary_sha256']
        for variant in row['variants'].values():variant.pop('ranks')
        cases.append({key:row[key] for key in ('batch_packets','test_passed','boot_id','evidence','resource_prechecks','variants',
            'paired_rank_median_bandwidth_ratio','polling_coverage_verified','poll_records_verified','summary_sha256')})
        cases[-1]['local_artifacts']=artifacts
    emit(dict(host=HOST,revision=REVISION,test_passed=True,cases=cases,batches_launched=2,retry=True,attempt=2,preflight_recovery=True,
        nominal_period_us=1.5,source_order='original operator order; independent source regions',
        reference_total_bytes=182540288,workload_trace_verified=True,build_reused=bool(built.get('reused'))))
    return 0

if __name__=='__main__':raise SystemExit(main())
