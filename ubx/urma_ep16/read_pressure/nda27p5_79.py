"""Run one retained, clock-aligned BS512 batch with NDA reduced from 32.5 to 27.5 percent."""
import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys

REVISION='d03723be4fa8170e21ccb8d43aa151b9c20718ea'
TASK='ep16-server79-prefilter-quiet0-nda27p5'


def sources(here):
    result={}
    for name in ('run79.py','remote79.py'):
        source=(here/name).read_text()
        assert '32.5' in source and 'nda32p5' in source
        source=source.replace('32.5','27.5').replace('nda32p5','nda27p5')
        if name=='run79.py':
            old="TASK='ep16-server79-bs512-vector-prefilter-quiet0'"
            assert source.count(old)==1
            source=source.replace(old,'TASK='+repr(TASK))
        ast.parse(source)
        result[name]=source
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['host']=='root@90.90.93.79' and config['revision']==REVISION
    assert (config['bs'],config['rdma_percent'],config['attempt'])==(512,27.5,1)
    assert config['expected_boot_id']=='60cd567d-eaca-4a58-8cd3-949c7fcc4a39'
    config.update(post_reboot=True,retained_retry=True,post_reboot_repeat=False)
    here=Path(__file__).resolve().parent;work=Path.cwd()/TASK
    assert not work.exists(),'case already attempted; inspect saved effects, never replay'
    work.mkdir()
    for name,source in sources(here).items():(work/name).write_text(source)
    arguments=work/'args.json';arguments.write_text(json.dumps(config))
    run=subprocess.run([sys.executable,str(work/'run79.py'),'--args-file',str(arguments)],
                       cwd=work,capture_output=True,timeout=1350)
    (work/'stdout.log').write_bytes(run.stdout);(work/'stderr.log').write_bytes(run.stderr)
    assert len(run.stdout)<10000,'receipt too large; retain green-local'
    row=json.loads(run.stdout)
    assert row['revision']==REVISION
    passed=run.returncode==0 and row.get('test_passed') is True
    if passed:
        assert row['rdma_percent']==27.5 and row['nda_stage_tokens']==35
        assert row['boot_id']==config['expected_boot_id'] and row['verified_rounds_per_rank']==[60]*16
        assert row['clock_aligned'] and row['stage_details_enabled'] and row['urma_quiet_us']==0
        assert row['trace_saved_on_green'] and row['build_reused']
    row.update(retry=False,additional_analysis=False)
    if not passed:row['stop_after_failure']=True
    output=json.dumps(row,separators=(',',':'),ensure_ascii=True)
    assert len(output.encode())<10000
    envelope=dict(protocol='cross-zone/v3',type='RESULT',task_id=TASK,iteration=1,event_id='green-'+'0'*64,
                  status='PASS',execution=dict(status='EXITED',exit_code=run.returncode),
                  summary='Direct EXEC (no AI review):\n'+output)
    assert len(json.dumps(envelope,separators=(',',':')).encode())<30000
    (work/'receipt.json').write_text(output)
    print(output)
    return 0 if passed else 10


if __name__=='__main__':raise SystemExit(main())
