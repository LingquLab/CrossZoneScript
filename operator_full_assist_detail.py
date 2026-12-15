"""Build a pinned mixed-role operator, clean/retry at most ten times, export only core tracks."""
import argparse
import contextlib
import json
import re
from pathlib import Path
import runpy
import traceback

QUERY = r'''import json,pathlib,statistics,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2];case=root/('operator-full-'+trial)/'groups4-bs512';mode=sys.argv[3];trace_all=sys.argv[4]=='true'
values={};rank_times={};round_means={};roles={};individual={}
for rank in range(16):
 rows=[json.loads(s) for s in (case/f'rank{rank}.jsonl').read_text().splitlines() if s.strip()]
 assert len(rows)==61 and [r['round'] for r in rows]==list(range(61))
 samples=[]
 for row in rows:
  assert row['verified'] is True and row['bs']==512 and row['receiver_quiet_us']==0
  assert row['profile_mode']==mode and row['clock_aligned'] is True
  assert bool(row['trace_enabled'])==(mode=='standard' and (trace_all or row['round'] in (0,60)))
  assert len(row['receiver_status'])==32 and not any(row['receiver_status'])
  assert {c['core'] for c in row['cores']}==set(range(56))
  assert all(c['status']==0 and c['dropped']==0 for c in row['cores'])
  assert sorted(c['business_worker'] for c in row['cores'] if c['business_role']=='receiver')==list(range(32))
  assert sorted(c['business_worker'] for c in row['cores'] if c['business_role']=='relay')==list(range(24))
  if not 10<=row['round']<60:continue
  origin=min(c['begin'] for c in row['cores'])
  span=(max(c['end'] for c in row['cores'])-origin)/1000;samples.append(span)
  round_means.setdefault(row['round'],[]).append(span)
  for name,cores in [('urma_relay',[c for c in row['cores'] if c['transport']==0]),
    ('sender_relay',[c for c in row['cores'] if c['business_role']=='relay']),
    ('rdma_relay',[c for c in row['cores'] if c['transport']==1 and c['business_role']=='relay']),
    ('rdma_receiver',[c for c in row['cores'] if c['transport']==1 and c['business_role']=='receiver']),
    ('dedicated_receiver',[c for c in row['cores'] if c['transport']==2])]:
   individual.setdefault(name,[]).extend((c['end']-origin)/1000 for c in cores)
   roles.setdefault(name,[]).append((max(c['end'] for c in cores)-origin)/1000)
  for transport in (('rdma','urma') if mode=='standard' else ()):
   qs=[q for q in row['queues'] if q['wqes'] and (q['core']%8>=4)==(transport=='rdma')]
   assert qs and all(q['status']==0 and q['completed']==q['producer'] for q in qs)
   for key,tick in [('first_doorbell',min(q['begin'] for q in qs)),('last_doorbell',max(q['end'] for q in qs)),
     ('last_cq_observed',max(q['cq_observed'] for q in qs))]:
    values.setdefault(transport+'_'+key+'_us',[]).append((tick-origin)/1000)
 rank_times[str(rank)]={'verified_rounds':61,'mean_us':statistics.mean(samples),'median_us':statistics.median(samples),
   'min_us':min(samples),'max_us':max(samples)}
means=[statistics.mean(v) for v in round_means.values()]
print(json.dumps({'evidence':str(case),'samples':800,'metric':'last local core exit minus first local core entry; independent barrier excluded',
 'rank_span_mean_us':statistics.mean(means),'min_round_mean_us':min(means),'max_round_mean_us':max(means),
 'per_rank':rank_times,'individual_exit_us':{k:statistics.mean(v) for k,v in individual.items()},'role_last_exit_mean_us':{k:statistics.mean(v) for k,v in roles.items()},
 'network_mean_us':{k:statistics.mean(v) for k,v in values.items()},'network_origin':'earliest local core entry on same rank',
 'cq_limit':'software CQ observation, not physical NIC completion'},separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert re.fullmatch('[0-9a-f]{40}',args['revision'])
    percent=args.get('rdma_percent_requested',14);assert percent in (13,14)
    expected_abi=args.get('expected_full_abi',4);assert expected_abi in (4,5)
    attempt_limit=args.get('attempt_limit',10);assert isinstance(attempt_limit,int) and 1<=attempt_limit<=10
    first_trial=args.get('first_trial',51201);assert isinstance(first_trial,int) and 51201<=first_trial<=51291
    assert args['host'] in ('root@90.90.93.79','root@90.90.93.188') and args['bs']==512 and args['receiver_quiet_us']==0
    assert args['source_repository']=='Choasp/UBX' and args['clock_aligned'] is True and args['profile_mode'] in ('standard','core-total')
    assert args['core_tracks_only'] is True and args['mixed_roles'] is True
    folder=Path(__file__).resolve().parent;prefix=args['revision'][:12];label='operator-full-assist-detail-'+prefix
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    state={'revision':args['revision'],'host':args['host'],'bs':512,'rdma_percent_requested':percent,
           'receiver_quiet_us':0,'profile_mode':args['profile_mode'],'clock_aligned':True,'core_tracks_only':True,
           'attempt_limit':attempt_limit,'attempts':[],'passed':False,'reboot':False,'phase':'building'}
    journal=Path(label+'.green.json')
    with journal.open('x',encoding='utf-8') as out:json.dump(state,out)
    stage=dict(args,operator_only=False,operator_test=True,qualification='',tail_diagnostics=False,sq_diagnostics=False)
    with Path(label+'-build.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        invoke(folder/'shared24/observer_stage.py',stage,label+'-build.args.json')
        invoke(folder/'operator_full_source_check.py',args,label+'-source.args.json')
    state['phase']='running';journal.write_text(json.dumps(state),encoding='utf-8')
    for attempt in range(1,attempt_limit+1):
        trial='trial'+str(first_trial+attempt-1);code=0;error=None
        current=dict(args,trial=trial,directory=str(Path(args['directory'])/trial),clear_occupants=True)
        with Path(label+'-'+trial+'.green.log').open('x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            try:invoke(folder/'operator_full_build_measure.py',current,label+'-'+trial+'.args.json')
            except SystemExit as exc:code=exc.code or 0
            except Exception as exc:
                code=1;error=type(exc).__name__+': '+str(exc)[:180];traceback.print_exc()
        report=Path('operator-full-'+prefix+'-'+trial+'.green.json')
        saved=json.loads(report.read_text(encoding='utf-8')) if report.is_file() else {};summary=saved.get('summary') or {}
        passed=(saved.get('remote_exit')==0 and summary.get('status')=='PASS' and summary.get('full_abi')==expected_abi
                and summary.get('receiver_workers')==32 and summary.get('relay_workers')==24
                and summary.get('profile_mode')==args['profile_mode'] and summary.get('trace_all_rounds',False)==args.get('trace_all_rounds',False) and summary.get('clock_aligned') is True
                and summary.get('rdma_percent_requested')==percent and summary.get('receiver_quiet_us')==0
                and summary.get('bs')==512 and summary.get('rounds')==61 and summary.get('measured_rounds')==50)
        record={'attempt':attempt,'trial':trial,'passed':passed,'exit_code':code,'evidence':saved.get('evidence'),
                'trace_count':saved.get('trace_count',0),'operator_launched':bool(saved.get('round_records'))}
        if error:record['error']=error
        state['attempts'].append(record);state['passed']=passed
        if passed and expected_abi==5:
            assert summary.get('receive_payload_offset')==288 and summary.get('rdma_epoch_flag') is False
            assert summary.get('rdma_header_padding_bytes')==32,'unexpected unified packet layout'
        if passed:
            state.update(successful_trial=trial,trace_directory=current['directory'],summary=summary,
                artifacts=saved.get('artifacts'),source_equivalence=saved.get('operator_source_equivalence'),phase='passed')
        journal.write_text(json.dumps(state),encoding='utf-8');print(json.dumps(record,separators=(',',':')),flush=True)
        if passed:
            # A measurement pass stops workload retries even when local artifact collection fails.
            assert code==0,'operator passed but collection failed; recover saved evidence without rerunning'
            timeline=Path(current['directory'])/'operator-full-bs512.trace.json'
            data=json.loads(timeline.read_text(encoding='utf-8'));tracks={}
            for event in data['traceEvents']:
                assert 0<=event['pid']<16 and 0<=event['tid']<56,'unexpected standalone CQ track'
                if event['ph']=='M' and event['name']=='thread_name':tracks.setdefault(event['pid'],set()).add(event['tid'])
            assert tracks=={r:set(range(56)) for r in range(16)},'missing core track'
            if args.get('trace_only',False):
                # 核轨道与校准模型验证完成后，再删除本轮已识别的本地中间文件。
                finalize=runpy.run_path(str(folder/'operator_full_core_trace_only.py'))['finalize']
                export=finalize(Path(current['directory']),
                    f'operator-full-bs512-rdma{percent}-'+('unified' if expected_abi==5 else 'baseline')+'-cores-only.trace',
                    f"Source: {args['revision']}, {trial}, BS512, RDMA{percent}%, quiet0. ")
                state['trace_export']=export
            remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
            result=remote(args['host'],['python3','-','/root/ubx-ep16-urma-'+prefix,trial,args['profile_mode'],json.dumps(args.get('trace_all_rounds',False))],QUERY.encode(),timeout=120)
            Path(label+'-timing.green.log').write_bytes(result.stdout+result.stderr)
            assert result.returncode==0,'passed run timing retrieval failed; retain local log, do not rerun'
            state.update(timing=json.loads(result.stdout),core_tracks_per_rank=56,standalone_cq_tracks=0,
                collection_completed=True,phase='complete')
            break
    if not state['passed']:state['phase']='exhausted'
    state['attempts_completed']=len(state['attempts']);journal.write_text(json.dumps(state),encoding='utf-8')
    value=json.dumps(state,separators=(',',':'));assert len(value.encode())<24000
    print(value,flush=True);raise SystemExit(0 if state['passed'] else 10)


if __name__=='__main__':main()
