"""Continue the failed detailed trial, allowing at most ten total attempts."""
import argparse
import contextlib
import json
from pathlib import Path
import runpy
import traceback


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['bs']==512 and args['receiver_quiet_us']==0
    assert args['profile_mode']=='standard' and args['clock_aligned'] is True
    prefix=args['revision'][:12];label='operator-full-detail-retry-'+prefix+'-after51203'
    previous=json.loads(Path('operator-full-detail-'+prefix+'-trial51203.green.json').read_text(encoding='utf-8'))
    assert previous['revision']==args['revision'] and previous['passed'] is False and previous['exit_code']==10
    state={'revision':args['revision'],'host':args['host'],'bs':512,'receiver_quiet_us':0,'profile_mode':'standard',
           'attempt_limit':10,'passed':False,'reboot':False,'attempts':[{'attempt':1,'trial':'trial51203',
           'passed':False,'exit_code':10,'evidence':previous.get('evidence'),'trace_count':previous.get('trace_count')}]}
    journal=Path(label+'.green.json')
    with journal.open('x',encoding='utf-8') as out:json.dump(state,out)
    folder=Path(__file__).resolve().parent
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    with Path(label+'-source.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        invoke(folder/'operator_full_source_check.py',args,label+'-source.args.json')
    for number in range(51204,51213):
        trial='trial'+str(number);code=0;error=None
        current=dict(args,trial=trial,directory=str(Path(args['directory'])/trial),clear_occupants=True)
        with Path(label+'-'+trial+'.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            try:invoke(folder/'operator_full_detail512.py',current,label+'-'+trial+'.args.json')
            except SystemExit as exc:code=exc.code or 0
            except Exception as exc:
                code=1;error=type(exc).__name__+': '+str(exc)[:180];traceback.print_exc()
        detail=Path('operator-full-detail-'+prefix+'-'+trial+'.green.json')
        saved=json.loads(detail.read_text(encoding='utf-8')) if detail.is_file() else {}
        raw=Path('operator-full-'+prefix+'-'+trial+'.green.json')
        measured=json.loads(raw.read_text(encoding='utf-8')) if raw.is_file() else {}
        passed=(saved.get('passed') is True or (measured.get('remote_exit')==0 and
                (measured.get('summary') or {}).get('status')=='PASS'))
        record={'attempt':number-51202,'trial':trial,'passed':passed,'exit_code':code,
                'evidence':saved.get('evidence',measured.get('evidence')),
                'trace_count':saved.get('trace_count',measured.get('trace_count',0))}
        if error:record['error']=error
        state['attempts'].append(record);state['passed']=passed
        if passed:
            state.update(successful_trial=trial,collection_completed=code==0 and bool(saved.get('timing')),
                         result=saved,phase='complete',exit_code=code)
        journal.write_text(json.dumps(state),encoding='utf-8');print(json.dumps(record,separators=(',',':')),flush=True)
        if passed:break
    if not state['passed']:state.update(phase='exhausted',exit_code=10)
    state['attempts_completed']=len(state['attempts']);journal.write_text(json.dumps(state),encoding='utf-8')
    value=json.dumps(state,separators=(',',':'));assert len(value.encode())<24000
    print(value,flush=True)
    raise SystemExit(state['exit_code'])


if __name__=='__main__':main()
