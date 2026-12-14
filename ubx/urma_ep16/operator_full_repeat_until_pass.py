"""Build once, then clean and run at most ten independent trials for one BS; stop at the first full pass."""
import argparse
import contextlib
import json
from pathlib import Path
import traceback
import runpy

invoke=runpy.run_path(str(Path(__file__).with_name("operator_full_build_measure.py")))["invoke"]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    assert args.get('clock_aligned') is True and args.get('profile_mode')=='core-total'
    folder=Path(__file__).resolve().parent
    bs=args.get('bs',512);assert bs in (32,64,128,256,512)
    quiet=args.get('receiver_quiet_us',0);assert quiet in (0,10,20)
    label='operator-full-rdma14-repeat-'+args['revision'][:12]+'-bs'+str(bs)+('-quiet'+str(quiet) if quiet else '')
    journal=Path(label+'.green.json')
    state={'revision':args['revision'],'host':args['host'],'rdma_percent_requested':14,
           'bs':bs,'receiver_quiet_us':quiet,'attempt_limit':10,'attempts':[],'passed':False,'reboot':False,'phase':'building'}
    with journal.open('x',encoding='utf-8') as out:json.dump(state,out)
    stage=dict(args,operator_only=False,operator_test=True,qualification='',tail_diagnostics=False,sq_diagnostics=False)
    with Path(label+'-build.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        invoke(folder/'shared24/observer_stage.py',stage,label+'-build.args.json')
    state['phase']='source-preflight';journal.write_text(json.dumps(state),encoding='utf-8')
    with Path(label+'-source-check.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        invoke(folder/'operator_full_source_check.py',args,label+'-source-check.args.json')
    state['phase']='running';journal.write_text(json.dumps(state),encoding='utf-8')
    for attempt in range(1,11):
        trial='trial'+str(bs*10000+quiet*100+attempt) if quiet else 'trial'+str(bs*100+attempt)
        current=dict(args,trial=trial,clear_occupants=True,directory=str(Path(args['directory'])/trial))
        current.pop('previous_trial',None)
        exit_code=0;error=None
        with Path(label+'-'+trial+'.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            try:
                invoke(folder/'operator_full_build_measure.py',current,label+'-'+trial+'.args.json')
            except SystemExit as exc:
                exit_code=exc.code or 0
            except Exception as exc:
                exit_code=1;error=type(exc).__name__+': '+str(exc)[:160];traceback.print_exc()
        report=Path('operator-full-'+args['revision'][:12]+'-'+trial+'.green.json')
        saved=json.loads(report.read_text(encoding='utf-8')) if report.is_file() else {}
        summary=saved.get('summary') or {}
        passed=(saved.get('remote_exit')==0 and summary.get('status')=='PASS' and
                summary.get('bs')==bs and summary.get('receiver_quiet_us',0)==quiet and summary.get('rdma_percent_requested')==14 and summary.get('profile_mode')=='core-total' and
                summary.get('clock_aligned') is True and (not quiet or summary.get('full_abi')==3) and summary.get('rounds')==61 and summary.get('measured_rounds')==50)
        record={'bs':bs,'receiver_quiet_us':quiet,'attempt':attempt,'trial':trial,'passed':passed,'exit_code':exit_code,
                'evidence':saved.get('evidence'),'trace_count':saved.get('trace_count',0)}
        if error:record['error']=error
        state['attempts'].append(record);state['passed']=passed
        if passed:
            state.update(phase='complete',successful_trial=trial,summary=summary,
                         trace_directory=current['directory'],collection_completed=exit_code==0)
        journal.write_text(json.dumps(state),encoding='utf-8')
        print(json.dumps(record,separators=(',',':')),flush=True)
        if passed:break
    if not state['passed']:
        state['phase']='exhausted';journal.write_text(json.dumps(state),encoding='utf-8')
    output={k:v for k,v in state.items() if k!='attempts'}
    output['attempts_completed']=len(state['attempts'])
    value=json.dumps(output,separators=(',',':'));assert len(value.encode())<15000
    print(value,flush=True)
    raise SystemExit(0 if state['passed'] else 10)


if __name__=='__main__':
    main()
