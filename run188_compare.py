"""Sequential standard-all and core-total campaigns for the weighted receiver candidate."""
import argparse, contextlib, json, os, runpy, sys, traceback
from pathlib import Path

HERE=Path(__file__).resolve().parent
REVISION='4a4d0f886e95f62a97939e8610bce933b629ea03'
HOST='root@90.90.93.188'

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    request=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert request==dict(revision=REVISION,host=HOST,attempt_limit=10,clear_occupants=True,
                         modes=['standard-all','core-total'])
    root=Path('weighted-profile-'+REVISION[:12]+'-server188').resolve();root.mkdir();os.chdir(root)
    remote=runpy.run_path(str(HERE/'operator_full_run.py'))['remote']
    probe=runpy.run_path(str(HERE/'run188.py'))['probe']
    result=remote(HOST,['python3','-'],probe.encode(),timeout=60)
    Path('probe.log').write_bytes(result.stderr)
    assert result.returncode==0,'server188 preflight failed'
    base=json.loads(result.stdout)
    runpy.run_path(str(HERE/'baseline_source.py'))['stage'](HOST)
    base.update(revision=REVISION,host=HOST,source_repository='Choasp/UBX',
        runtime_revision='67e7f1da3dfcb934fc7ef6bcf8a758fd7748dd57',
        operator_revision='5ec5eaaee3c6375841643bacf5f4ed6568da872a',
        expected_operator_changes=['include/ubx/ep16_flag_pipeline.h','include/ubx/operator_full_relay.h',
            'include/ubx/receiver_engine.h','kernel/operator_head.cpp','include/ubx/operator_full_receiver.h',
            'include/ubx/ep16_receiver_control.h','kernel/dispatch.cpp'],
        attempt_limit=10,clear_occupants=True,allow_unknown_npu_query=False,
        bs=512,clock_aligned=True,receiver_quiet_us=0,core_tracks_only=True,mixed_roles=True,
        trace_only=False,expected_full_abi=4,rdma_percent_requested=14)
    invoke=runpy.run_path(str(HERE/'operator_full_build_measure.py'))['invoke']
    reports={}
    for mode,trial in [('standard-all',51221),('core-total',51241)]:
        local=root/mode;local.mkdir();os.chdir(local)
        args=dict(base,first_trial=trial,profile_mode='standard' if mode=='standard-all' else 'core-total',
            trace_all_rounds=mode=='standard-all',
            directory=str(Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\server188')/
                ('operator-full-bs512-weighted-'+REVISION[:12])/mode))
        code=0
        with open('campaign.log','x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            try:invoke(HERE/'operator_full_assist_detail.py',args,'campaign.json')
            except SystemExit as exc:code=exc.code or 0
            except Exception:
                code=1;traceback.print_exc()
        journal=local/('operator-full-assist-detail-'+REVISION[:12]+'.green.json')
        state=json.loads(journal.read_text(encoding='utf-8')) if journal.exists() else {}
        out={k:state.get(k) for k in ['phase','passed','trace_directory','core_tracks_per_rank',
                                     'standalone_cq_tracks','source_equivalence','timing']}
        out.update(profile_mode=args['profile_mode'],trace_all_rounds=args['trace_all_rounds'],exit_code=code)
        out['attempts']=[{k:item[k] for k in ['trial','passed','trace_count','operator_launched']} for item in state.get('attempts',[])]
        out['cleanup_signal_count']=0
        for file in local.glob('*release.green.log'):
            try:out['cleanup_signal_count']+=len(json.loads(file.read_bytes())['signals'])
            except (ValueError,KeyError):pass
        reports[mode]=out
        (root/'comparison.json').write_text(json.dumps(dict(revision=REVISION,modes=reports)),encoding='utf-8')
    output=dict(revision=REVISION,host=HOST,modes=reports,
                passed=all(v['phase']=='complete' and v['passed'] and v['exit_code']==0 for v in reports.values()))
    text=json.dumps(output,separators=(',',':'));assert len(text.encode())<16000
    print(text)
    raise SystemExit(0 if output['passed'] else 1)

if __name__=='__main__':main()
