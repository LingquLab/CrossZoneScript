"""Run synchronized BS256 receiver quiet10/20 trials with the established cleanup/retry procedure."""
import argparse
import contextlib
import json
from pathlib import Path
import runpy
import traceback

invoke=runpy.run_path(str(Path(__file__).with_name('operator_full_build_measure.py')))['invoke']


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['bs']==256
    assert args['source_repository']=='Choasp/UBX'
    assert args['clock_aligned'] is True and args['profile_mode']=='core-total'
    folder=Path(__file__).resolve().parent
    label='operator-full-quiet-matrix-'+args['revision'][:12]+'-bs256'
    journal=Path(label+'.green.json')
    state={'revision':args['revision'],'runtime_revision':args['runtime_revision'],'bs':256,
           'receiver_quiet_us':[10,20],'cases':[],'reboot':False}
    with journal.open('x',encoding='utf-8') as out:json.dump(state,out)
    for quiet in state['receiver_quiet_us']:
        current=dict(args,receiver_quiet_us=quiet,directory=str(Path(args['directory'])/('quiet'+str(quiet))))
        code=0;error=None
        with Path(label+'-quiet'+str(quiet)+'.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            try:
                invoke(folder/'operator_full_repeat_until_pass.py',current,label+'-quiet'+str(quiet)+'.args.json')
            except SystemExit as exc:code=exc.code or 0
            except Exception as exc:
                code=1;error=type(exc).__name__+': '+str(exc)[:160];traceback.print_exc()
        path=Path('operator-full-rdma14-repeat-'+args['revision'][:12]+'-bs256-quiet'+str(quiet)+'.green.json')
        saved=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        summary=saved.get('summary') or {}
        result={'receiver_quiet_us':quiet,'bs':256,'passed':saved.get('passed',False),'exit_code':code,
                'attempts':saved.get('attempts',[]),'successful_trial':saved.get('successful_trial'),
                'trace_directory':saved.get('trace_directory'),'collection_completed':saved.get('collection_completed',False),
                'timing_us':summary.get('aggregate'),'clock_entry_spread_us':summary.get('clock_entry_spread_us')}
        if error:result['error']=error
        state['cases'].append(result);journal.write_text(json.dumps(state),encoding='utf-8')
        print(json.dumps(result,separators=(',',':')),flush=True)
    passed=all(row['passed'] for row in state['cases'])
    state['passed']=passed;journal.write_text(json.dumps(state),encoding='utf-8')
    print(json.dumps({'matrix_complete':True,'passed':passed,'receiver_quiet_us':state['receiver_quiet_us'],
                      'passed_quiet_us':[row['receiver_quiet_us'] for row in state['cases'] if row['passed']],
                      'bs':256,'revision':args['revision'],'runtime_revision':args['runtime_revision'],'reboot':False}),flush=True)
    raise SystemExit(0 if passed else 10)


if __name__=='__main__':
    main()
