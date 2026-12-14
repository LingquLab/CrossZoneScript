"""Run BS128/256 serially, retaining independent retries and compact timing summaries."""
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
    assert args['host']=='root@90.90.93.79'
    folder=Path(__file__).resolve().parent
    label='operator-full-bs-matrix-'+args['revision'][:12]
    journal=Path(label+'.green.json')
    state={'revision':args['revision'],'operator_revision':args['operator_revision'],
           'batch_sizes':[128,256],'cases':[],'reboot':False}
    with journal.open('x',encoding='utf-8') as out:json.dump(state,out)
    for bs in state['batch_sizes']:
        current=dict(args,bs=bs,directory=str(Path(args['directory'])/('bs'+str(bs))))
        code=0;error=None
        with Path(label+'-bs'+str(bs)+'.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            try:
                invoke(folder/'operator_full_repeat_until_pass.py',current,label+'-bs'+str(bs)+'.args.json')
            except SystemExit as exc:code=exc.code or 0
            except Exception as exc:
                code=1;error=type(exc).__name__+': '+str(exc)[:160];traceback.print_exc()
        path=Path('operator-full-rdma14-repeat-'+args['revision'][:12]+'-bs'+str(bs)+'.green.json')
        saved=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        summary=saved.get('summary') or {}
        result={'bs':bs,'passed':saved.get('passed',False),'exit_code':code,
                'attempts':saved.get('attempts',[]),'successful_trial':saved.get('successful_trial'),
                'trace_directory':saved.get('trace_directory'),'collection_completed':saved.get('collection_completed',False),
                'timing_us':summary.get('aggregate'),'clock_entry_spread_us':summary.get('clock_entry_spread_us')}
        if error:result['error']=error
        state['cases'].append(result);journal.write_text(json.dumps(state),encoding='utf-8')
        print(json.dumps(result,separators=(',',':')),flush=True)
    passed=all(row['passed'] for row in state['cases'])
    state['passed']=passed;journal.write_text(json.dumps(state),encoding='utf-8')
    print(json.dumps({'matrix_complete':True,'passed':passed,'batch_sizes':state['batch_sizes'],
                      'passed_bs':[row['bs'] for row in state['cases'] if row['passed']],
                      'revision':args['revision'],'operator_revision':args['operator_revision'],'reboot':False}),flush=True)
    raise SystemExit(0 if passed else 10)


if __name__=='__main__':
    main()
