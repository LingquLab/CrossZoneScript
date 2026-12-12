"""Build the receiver-local quiet candidate, reboot server79 once, then test one BS512 NDA27.5/quiet25 batch."""
import argparse
import ast
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

REVISION='6f876d5f220275881ba2ee150f4f09b05f2463ee'
PREVIOUS='d03723be4fa8170e21ccb8d43aa151b9c20718ea'
TASK='ep16-server79-receiver-self-quiet25-nda27p5-reboot8'
REQUEST='server79-reboot-20261212-8'


def replace_once(source,before,after):
    assert source.count(before)==1,before
    return source.replace(before,after)


def sources(here):
    result={}
    for name in ('run79.py','remote79.py'):
        source=(here/name).read_text()
        if name=='run79.py':
            source=replace_once(source,"TASK='ep16-server79-bs512-vector-prefilter-quiet0'",'TASK='+repr(TASK))
        source=source.replace(PREVIOUS,REVISION).replace('32.5','27.5').replace('nda32p5','nda27p5')
        source=source.replace('quiet0','quiet25').replace('post-reboot7','post-reboot8')
        if name=='remote79.py':
            source=replace_once(source,"'--urma-quiet-us','0'","'--urma-quiet-us','25'")
            source=replace_once(source,"row.get('urma_quiet_us')==0 and row.get('urma_quiet_cycles')==0",
                                "row.get('urma_quiet_us')==25 and row.get('urma_quiet_cycles')>0")
            source=replace_once(source,"assert summary['urma_quiet_us']==0","assert summary['urma_quiet_us']==25")
            source=replace_once(source,"result['urma_quiet_us']=0","result['urma_quiet_us']=25")
            before="            assert not any(event['name'].startswith('Quiet ') or event['name']=='quiet_wait' for event in events),'zero quiet executed quiet logic'"
            source=replace_once(source,before,"            quiet=analyze_quiet25(events)\n            result['quiet_analysis']=quiet")
            source=replace_once(source,'quiet_spans=0,','quiet_spans=quiet[\'quiet_spans\'],')
            source=replace_once(source,'def main():',(here/'quiet25_remote_check.py').read_text()+'\n\ndef main():')
        else:
            source=replace_once(source,"'trace_milestones','read_pressure_analysis','urma_quiet_us')",
                                "'trace_milestones','read_pressure_analysis','urma_quiet_us','quiet_analysis')")
        ast.parse(source);result[name]=source
    reboot=runpy.run_path(str(here/'reboot7_test79.py'))
    reboot['reboot_source'].__globals__.update(REVISION=REVISION,REQUEST=REQUEST)
    source=reboot['reboot_source'](here).replace(PREVIOUS[:12],REVISION[:12])
    ast.parse(source);result['reboot79.py']=source
    return result


def emit(row):
    text=json.dumps(row,separators=(',',':'),ensure_ascii=True);assert len(text.encode())<12500
    envelope=dict(protocol='cross-zone/v3',type='RESULT',event_id='green-'+'0'*64,task_id=TASK,iteration=1,
                  status='PASS',execution=dict(status='EXITED',exit_code=0),summary='Direct EXEC (no AI review):\n'+text)
    assert len(json.dumps(envelope,separators=(',',':')).encode())<30000
    print(text)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['host']=='root@90.90.93.79' and config['revision']==REVISION
    assert (config['bs'],config['rdma_percent'],config['attempt'],config['urma_quiet_us'])==(512,27.5,1,25)
    # Git for Windows creates .git/objects below the staging temporary directory.
    # Keep this task root short instead of nesting the full protocol task ID.
    here=Path(__file__).resolve().parent;work=Path.cwd()/'q25r8'
    assert not work.exists(),'reboot/build/test already attempted; inspect saved effects, never replay'
    work.mkdir();os.chdir(work)
    for name,source in sources(here).items():(work/name).write_text(source)
    arguments=work/'stage-args.json'
    arguments.write_text(json.dumps(dict(host=config['host'],revision=REVISION,qualification='',
        clock_source=config['clock_source'],clock_install=config['clock_install'],tail_diagnostics=True)))
    build=subprocess.run([sys.executable,str(here.parent/'shared24/stage.py'),'--args-file',str(arguments)],
                         cwd=work,capture_output=True,timeout=2400)
    (work/'build.stdout.log').write_bytes(build.stdout);(work/'build.stderr.log').write_bytes(build.stderr)
    result=dict(host=config['host'],revision=REVISION,test_passed=False,reboot_issued=False,test_launched=False)
    if build.returncode:
        result.update(phase='build',error='native build failed; inspect retained build logs',stop_after_failure=True)
        emit(result);return 10
    built=json.loads(build.stdout);assert built['revision']==REVISION
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/scp.exe'
    scp=str(win) if win.exists() else shutil.which('scp');assert scp
    resource=here.parent.parent/'urma_bandwidth/release_devices79_compatible.py'
    copied=subprocess.run([scp,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
        str(resource),config['host']+':/root/ubx-ep16-urma-'+REVISION[:12]+'/read-pressure-release.py'],capture_output=True,timeout=60)
    assert copied.returncode==0,'resource helper upload failed; reboot/test not issued'
    (work/'occupancy.py').write_bytes((here.parent/'occupancy.py').read_bytes())
    arguments=work/'reboot-args.json';arguments.write_text(json.dumps(dict(host=config['host'],request_id=REQUEST)))
    result['reboot_issued']=True
    reboot=subprocess.run([sys.executable,str(work/'reboot79.py'),'--args-file',str(arguments)],cwd=work,capture_output=True,timeout=750)
    (work/'reboot.stdout.log').write_bytes(reboot.stdout);(work/'reboot.stderr.log').write_bytes(reboot.stderr)
    state=json.loads(reboot.stdout);result['reboot']=state
    if reboot.returncode or not state.get('reboot_completed'):
        result.update(phase='reboot recovery',stop_after_failure=True);emit(result);return 10
    assert state['after']['boot_id']!=state['before']['boot_id']
    config.update(retained_retry=True,post_reboot=True,post_reboot_repeat=False,expected_boot_id=state['after']['boot_id'])
    arguments=work/'test-args.json';arguments.write_text(json.dumps(config))
    result['test_launched']=True
    test=subprocess.run([sys.executable,str(work/'run79.py'),'--args-file',str(arguments)],cwd=work,capture_output=True,timeout=1350)
    (work/'test.stdout.log').write_bytes(test.stdout);(work/'test.stderr.log').write_bytes(test.stderr)
    row=json.loads(test.stdout);assert row['revision']==REVISION
    result.update(test=row,test_passed=bool(test.returncode==0 and row.get('test_passed')),
                  phase='complete' if test.returncode==0 else 'test failed',retry=False)
    if result['test_passed']:
        assert row['rdma_percent']==27.5 and row['urma_quiet_us']==25 and row['nda_stage_tokens']==35
        assert row['boot_id']==state['after']['boot_id'] and row['verified_rounds_per_rank']==[60]*16
        assert row['trace_saved_on_green'] and row['quiet_analysis']['receiver_remote_poll_after_deadline_verified']
    else:result['stop_after_failure']=True
    (work/'receipt.json').write_text(json.dumps(result));emit(result)
    return 0 if result['test_passed'] else 10


if __name__=='__main__':raise SystemExit(main())
