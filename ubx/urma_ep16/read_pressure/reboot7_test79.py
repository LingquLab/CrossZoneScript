"""Reboot the authorized server79 once, verify recovery, then run one retained BS512 batch."""
import argparse
import ast
import json
import os
from pathlib import Path
import subprocess
import sys

HOST='root@90.90.93.79'
REVISION='d03723be4fa8170e21ccb8d43aa151b9c20718ea'
REQUEST='server79-reboot-20261212-7'
TASK='ep16-server79-prefilter-quiet0-reboot7-test'


def reboot_source(here):
    source=(here.parent/'server79_reboot.py').read_text()
    assert source.count('server79-reboot-20261211-1')==1
    source=source.replace('server79-reboot-20261211-1',REQUEST)
    old="for revision in ('904079d14f44','ccfe74629aad'):"
    assert source.count(old)==1
    source=source.replace(old,"for revision in ('d03723be4fa8',):")
    old="after['visible_devices']==list(range(16))"
    assert source.count(old)==2
    ready="(after['visible_devices']==list(range(16)) and {x['nic'] for x in after['nic_ports']}=={'hrn5_'+str(i) for i in range(8)} and all(x['state']=='4: ACTIVE' for x in after['nic_ports']) and after['retained_builds']['d03723be4fa8']=={'build-revision':'"+REVISION+"','build-status.txt':'complete 0'})"
    source=source.replace(old,ready)
    ast.parse(source)
    return source


def emit(result):
    output=json.dumps(result,separators=(',',':'),ensure_ascii=True)
    assert len(output.encode())<12500
    envelope=dict(protocol='cross-zone/v3',type='RESULT',event_id='green-'+'0'*64,
                  task_id=TASK,iteration=1,status='PASS',execution=dict(status='EXITED',exit_code=0),
                  summary='Direct EXEC (no AI review):\n'+output)
    assert len(json.dumps(envelope,separators=(',',':')).encode())<30000
    print(output)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['host']==HOST and config['revision']==REVISION
    assert (config['bs'],config['rdma_percent'],config['attempt'])==(512,32.5,1)
    here=Path(__file__).resolve().parent
    work=Path.cwd()/TASK
    assert not work.exists(),'reboot/test directory exists; inspect saved effects, never replay'
    work.mkdir();os.chdir(work)
    (work/'reboot79.py').write_text(reboot_source(here))
    (work/'occupancy.py').write_bytes((here.parent/'occupancy.py').read_bytes())
    arguments=work/'reboot-args.json'
    arguments.write_text(json.dumps(dict(host=HOST,request_id=REQUEST)))
    reboot=subprocess.run([sys.executable,str(work/'reboot79.py'),'--args-file',str(arguments)],
                          cwd=work,capture_output=True,timeout=750)
    (work/'reboot.stdout.log').write_bytes(reboot.stdout)
    (work/'reboot.stderr.log').write_bytes(reboot.stderr)
    assert len(reboot.stdout)<10000,'reboot receipt too large; inspect saved journal'
    state=json.loads(reboot.stdout)
    result=dict(host=HOST,revision=REVISION,reboot=state,test_launched=False)
    if reboot.returncode or not state.get('reboot_completed'):
        result.update(test_passed=False,phase='reboot recovery',stop_after_failure=True)
        emit(result);return 10
    assert state['after']['boot_id']!=state['before']['boot_id']
    config.update(retained_retry=True,post_reboot=True,expected_boot_id=state['after']['boot_id'])
    arguments=work/'test-args.json';arguments.write_text(json.dumps(config))
    result['test_launched']=True
    test=subprocess.run([sys.executable,str(here/'run79.py'),'--args-file',str(arguments)],
                        cwd=work,capture_output=True,timeout=1350)
    (work/'test.stdout.log').write_bytes(test.stdout)
    (work/'test.stderr.log').write_bytes(test.stderr)
    assert len(test.stdout)<10000,'test receipt too large; retain green-local'
    row=json.loads(test.stdout)
    assert row['host']==HOST and row['revision']==REVISION
    result.update(test=row,test_passed=bool(test.returncode==0 and row.get('test_passed')),
                  phase='complete' if test.returncode==0 else 'test failed',retry=False)
    if result['test_passed']:
        assert row['boot_id']==state['after']['boot_id'] and row['verified_rounds_per_rank']==[60]*16
        assert row['trace_saved_on_green'] and row['urma_quiet_us']==0
    else:result['stop_after_failure']=True
    output=json.dumps(result,separators=(',',':'),ensure_ascii=True)
    (work/'receipt.json').write_text(output)
    emit(result)
    return 0 if result['test_passed'] else 10


if __name__=='__main__':raise SystemExit(main())
