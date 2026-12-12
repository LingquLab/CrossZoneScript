"""Build and test the receiver-self/4P-direct candidate once on confirmed reboot6."""
import argparse
import ast
import json
from pathlib import Path
import re
import subprocess
import sys

from clean_devices79 import REVISION as PREVIOUS_REVISION, prepare, replace_once

REVISION='2a342af7997289ffd82b403d722fc4cd5362cb5c'
TASK='ep16-server79-shared24-self-direct-post-reboot6'


def sources(here):
    entry,remote=prepare(here)
    assert entry.count(PREVIOUS_REVISION)==1 and remote.count(PREVIOUS_REVISION)==1
    entry=entry.replace(PREVIOUS_REVISION,REVISION)
    remote=remote.replace(PREVIOUS_REVISION,REVISION)
    old='shared24-clean-npu-nic-1';suffix='shared24-self-direct-post-reboot6-1'
    assert entry.count(old)==4 and remote.count(old)==1
    entry=entry.replace(old,suffix);remote=remote.replace(old,suffix)
    entry=replace_once(entry,"TASK='ep16-server79-shared24-clean-npu-nic-bs512'",'TASK='+repr(TASK))
    entry=replace_once(entry,"assert config.get('post_reboot') is False","assert config.get('post_reboot') is True")
    entry=replace_once(entry,"'test_passed','boot_id','phase'","'test_passed','boot_id','post_reboot','phase'")
    result={'run79.py':entry,'remote.py':remote,
            'stage.py':(here/'stage.py').read_text(),'build.sh':(here/'build.sh').read_text()}
    for name,source in result.items():
        if name.endswith('.py'):ast.parse(source)
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['host']=='root@90.90.93.79' and config['revision']==REVISION
    assert (config['bs'],config['rdma_percent'],config['attempt'],config['post_reboot'])==(512,32.5,1,True)
    assert re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',config['expected_boot_id'])
    assert config['expected_boot_id']!='6226e36e-c664-467a-8bde-f9c01107344b'
    here=Path(__file__).resolve().parent
    work=Path.cwd()/(TASK+'-1')
    assert not work.exists(),'case already attempted; inspect saved effects, never replay'
    work.mkdir()
    for name,source in sources(here).items():(work/name).write_text(source,encoding='utf-8')
    arguments=work/'args.json';arguments.write_text(json.dumps(config))
    try:
        run=subprocess.run([sys.executable,str(work/'run79.py'),'--args-file',str(arguments)],
                           cwd=work,capture_output=True,timeout=3100)
        (work/'entry.stdout.log').write_bytes(run.stdout);(work/'entry.stderr.log').write_bytes(run.stderr)
        assert len(run.stdout)<9000,'compact receipt too large; retain green-local'
        row=json.loads(run.stdout) if run.stdout else dict(host=config['host'],revision=REVISION,
            test_passed=False,phase='entry',error='entry emitted no receipt; inspect saved logs',exit_code=run.returncode)
        assert row.get('revision')==REVISION
        code=run.returncode
        if code==0:
            assert row.get('test_passed') and row['verified_rounds_per_rank']==[60]*16
            assert row['boot_id']==config['expected_boot_id'] and row['trace_saved_on_green']
    except subprocess.TimeoutExpired as error:
        (work/'entry.stdout.log').write_bytes(error.stdout or b'')
        (work/'entry.stderr.log').write_bytes(error.stderr or b'')
        row=dict(host=config['host'],revision=REVISION,test_passed=False,phase='entry',
                 error='bounded entry timeout; inspect saved effects before any repeat',effects_unknown=True)
        code=10
    row.update(retry=False,additional_analysis=False)
    if code:row['stop_after_failure']=True
    output=json.dumps(row,separators=(',',':'),ensure_ascii=True)
    envelope=dict(protocol='cross-zone/v3',type='RESULT',task_id=TASK,iteration=1,event_id='green-'+'0'*64,
                  status='PASS',execution=dict(exit_code=code,status='EXITED'),summary='Direct EXEC (no AI review):\n'+output)
    assert len(output.encode())<9000 and len(json.dumps(envelope,ensure_ascii=True).encode())<30000
    (work/'receipt.json').write_text(output)
    print(output);return code


if __name__=='__main__':raise SystemExit(main())
