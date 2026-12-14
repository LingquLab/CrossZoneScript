""".188每次清理后测试，最多十次；失败直接继续，首次完整通过立即停止。"""
import argparse
from contextlib import redirect_stderr,redirect_stdout
import json
from pathlib import Path
import re
import runpy
import sys


def run_batch(args,folder,remote,invoke):
    revision=runpy.run_path(str(folder/'operator_full_clock188.py'))['REVISION']
    assert args['host']=='root@90.90.93.188' and args['revision']==revision
    assert args['authorize_cleanup'] is True and args['max_attempts']==10
    assert type(args['start_trial']) is int and args['start_trial']>=5
    assert re.fullmatch('[a-zA-Z0-9_-]{1,64}',args['batch_id'])
    assert args['clock_sync'] is True and args['reboot_before_test'] is False
    prefix='server188-'+args['batch_id'];receipt=Path(prefix+'.green.json')
    assert not receipt.exists(),'batch already exists; read saved status instead of replay'
    trials=['trial'+str(args['start_trial']+n) for n in range(args['max_attempts'])]
    directories=[str(Path(args['directory_base'])/('operator-full-bs512-clock-sync-'+revision[:7]+'-'+trial)) for trial in trials]
    for trial,directory in zip(trials,directories):
        assert not Path('server188-full-mixed-'+revision[:12]+'-'+trial+'.green.json').exists(), 'saved trial exists'
        assert not Path(directory).exists(),'trace directory already exists'
    state=dict(host=args['host'],revision=revision,batch_id=args['batch_id'],max_attempts=10,
               phase='preflight',test_passed=False,attempts=[],reboot=False)
    def save():receipt.write_text(json.dumps(state),encoding='utf-8')
    save()
    # 先确认新的远端trial名称均未使用，不覆盖任何历史结果。
    query="import json,pathlib,sys;root=pathlib.Path(sys.argv[1]);trials=json.loads(sys.argv[2]);print(json.dumps([trial for trial in trials if any((root/(('operator-full-'+trial)+suffix)).exists() for suffix in ('','-config.json','-calibration'))]))"
    checked=remote(args['host'],['python3','-I','-c',query,'/root/ubx-ep16-urma-'+revision[:12],json.dumps(trials)],timeout=30)
    assert checked.returncode==0 and not json.loads(checked.stdout),'remote trials already exist or state unknown'
    cleanup=runpy.run_path(str(folder/'operator188_cleanup.py'))['CLEANUP']
    for attempt,(trial,directory) in enumerate(zip(trials,directories),1):
        item=dict(attempt=attempt,trial=trial,phase='cleanup',validation_passed=False)
        state['attempts'].append(item);state['phase']='running';save()
        cleaned=None
        try:
            cleaned=remote(args['host'],['timeout','--kill-after=5s','150s','python3','-I','-'],cleanup.encode(),timeout=180)
            Path(prefix+'-'+trial+'-cleanup.green.log').write_bytes(cleaned.stdout+cleaned.stderr)
            data=json.loads(cleaned.stdout)
            item['cleaned_pids']=len(data.get('term',[]))+len(set(data.get('kill',[]))-set(data.get('term',[])))
            item['cleanup_ready']=cleaned.returncode==0 and data.get('ready') is True
        except Exception:
            item['cleanup_ready']=False
        if not item['cleanup_ready']:
            item['phase']='cleanup_failed';save();continue
        item['phase']='testing';save()
        test=dict(host=args['host'],revision=revision,trial=trial,directory=directory,
                  clock_sync=True,reboot_before_test=False,trace_first_round=True,
                  require_local_sync=True,source_manifest='operator_local_sync_sources.json',urma_only=False)
        code=0
        # 中途只保留原始输出和退出状态，不运行诊断或修改测试参数。
        with Path(prefix+'-'+trial+'-test.green.log').open('w',encoding='utf-8') as log:
            try:
                with redirect_stdout(log),redirect_stderr(log):
                    invoke(folder/'operator_full_clock188.py',test,prefix+'-'+trial+'.args.json')
            except SystemExit as error:code=error.code if isinstance(error.code,int) else 10
            except Exception:code=10
        path=Path('server188-full-mixed-'+revision[:12]+'-'+trial+'.green.json')
        record=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        item.update(test_exit=code,workload_launched=record.get('workload_launched'),
                    validation_passed=code==0 and record.get('validation_passed') is True and record.get('phase')=='complete')
        item['phase']='passed' if item['validation_passed'] else 'failed';save()
        if item['validation_passed']:
            state.update(test_passed=True,phase='complete',winning_trial=trial,
                         metrics=record.get('metrics',{}),device_timing_statistics=record.get('device_timing_statistics',{}),
                         trace=record.get('trace'),clock_alignment=record.get('clock_alignment',{}))
            save();break
    if not state['test_passed']:
        state['phase']='exhausted';save()
    return state


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    folder=Path(__file__).resolve().parent
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    state=run_batch(args,folder,remote,invoke)
    value=json.dumps(state,separators=(',',':'));assert len(value.encode())<11000
    print(value)
    return 0 if state['test_passed'] else 10


if __name__=='__main__':
    raise SystemExit(main())
