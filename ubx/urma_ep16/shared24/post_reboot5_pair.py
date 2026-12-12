"""Run at most two sequential BS512 batches on one boot and retained build; stop immediately after a failure."""
import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys

from clean_devices79 import REVISION,prepare,replace_once

TASK='ep16-server79-shared24-post-reboot5-pair'
BOOT='6226e36e-c664-467a-8bde-f9c01107344b'


def batch_sources(here,batch):
    assert batch in (1,2)
    entry,remote=prepare(here)
    suffix='shared24-post-reboot5-'+str(batch)
    old='shared24-clean-npu-nic-1'
    assert entry.count(old)==4 and remote.count(old)==1
    entry=entry.replace(old,suffix);remote=remote.replace(old,suffix)
    entry=replace_once(entry,"TASK='ep16-server79-shared24-clean-npu-nic-bs512'",'TASK='+repr(TASK))
    entry=replace_once(entry,"assert config.get('post_reboot') is False","assert config.get('post_reboot') is True")
    entry=replace_once(entry,"'test_passed','boot_id','phase'","'test_passed','boot_id','post_reboot','phase'")
    stage=(here/'stage.py').read_text()
    stage=replace_once(stage," if state['exists']:\n"," assert state['exists'],'retained build missing; stop without rebuild'\n if state['exists']:\n")
    if batch==2:
        marker="    hardware=root/'source/dispatch/dispatch-release/tests/hardware';sys.path.insert(0,str(hardware))"
        remote=replace_once(remote,marker,"    assert provenance==config['reference_provenance'],'build artifacts differ from the passing first batch'\n"+marker)
    marker="    built=json.loads(staged.stdout)"
    entry=replace_once(entry,marker,marker+"\n    assert built.get('reused') is True,'retained build required'")
    for source in (entry,remote,stage):ast.parse(source)
    return {'run79.py':entry,'remote.py':remote,'stage.py':stage,'build.sh':(here/'build.sh').read_text()}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['host']=='root@90.90.93.79' and config['revision']==REVISION
    assert config['expected_boot_id']==BOOT and config['post_reboot'] is True
    assert (config['bs'],config['rdma_percent'],config['attempt'])==(512,32.5,1)
    here=Path(__file__).resolve().parent
    destination=Path.cwd()/'ep16-server79-shared24-post-reboot5-pair'
    assert not destination.exists(),'pair already attempted; inspect its journal, never replay'
    destination.mkdir()
    journal=destination/'pair-receipt.json'
    state=dict(host=config['host'],revision=REVISION,expected_boot_id=BOOT,batches=[],
               policy='launch batch two only after batch one passes; stop on any failure',phase='prepared')
    def save():journal.write_text(json.dumps(state))
    save();exit_code=10
    for batch in (1,2):
        work=destination/('batch'+str(batch));work.mkdir()
        for name,source in batch_sources(here,batch).items():(work/name).write_text(source,encoding='utf-8')
        arguments=work/'args.json';arguments.write_text(json.dumps(config))
        state.update(phase='running',active_batch=batch);save()
        try:
            run=subprocess.run([sys.executable,str(work/'run79.py'),'--args-file',str(arguments)],cwd=work,capture_output=True,timeout=1200)
            (work/'entry.stdout.log').write_bytes(run.stdout);(work/'entry.stderr.log').write_bytes(run.stderr)
            assert len(run.stdout)<9000,'batch receipt exceeds expected compact bound'
            row=json.loads(run.stdout) if run.stdout else dict(test_passed=False,phase='entry',error='entry emitted no receipt',exit_code=run.returncode)
        except subprocess.TimeoutExpired as error:
            (work/'entry.stdout.log').write_bytes(error.stdout or b'');(work/'entry.stderr.log').write_bytes(error.stderr or b'')
            state['batches'].append(dict(batch=batch,test_passed=False,phase='entry',error='batch timeout; inspect partial effects before any repeat',effects_unknown=True));save();break
        assert row.get('revision',REVISION)==REVISION
        row['batch']=batch;state['batches'].append(row);save()
        if run.returncode or not row.get('test_passed'):
            state['phase']='stopped_after_failure';save();break
        assert row['boot_id']==BOOT and row['build_reused'] is True
        assert row['verified_rounds_per_rank']==[60]*16
        if batch==1:config['reference_provenance']=row['provenance']
        else:
            assert row['provenance']==state['batches'][0]['provenance']
            state['phase']='complete';exit_code=0;save()
    state.pop('active_batch',None)
    state.update(batches_launched=len(state['batches']),both_passed=exit_code==0,retry_after_failure=False)
    save()
    output=json.dumps(state,separators=(',',':'),ensure_ascii=True)
    envelope=dict(protocol='cross-zone/v3',type='RESULT',task_id=TASK,iteration=1,event_id='green-'+'0'*64,
                  status='PASS',execution=dict(exit_code=exit_code,status='EXITED'),summary='Direct EXEC (no AI review):\n'+output)
    assert len(output.encode())<20000 and len(json.dumps(envelope,ensure_ascii=True).encode())<30000
    print(output);return exit_code


if __name__=='__main__':raise SystemExit(main())
