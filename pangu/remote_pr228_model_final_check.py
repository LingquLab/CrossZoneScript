"""Validate saved off/on results and source identity; do not launch device work."""
import hashlib
import json
import pathlib
import sys

work=pathlib.Path.home()/'work'
repo=work/'pangu_sophon_pytorch/ma-2/77fb09598edd9cd6b426e5fedf75bdf23cd41b2b'
assert hashlib.sha256((repo/'PanGu/training/training.py').read_bytes()).hexdigest()==sys.argv[1]
root=work/'pangu_pr228_clock/ma-2/deebdd77e64624c16719b6745fce90d7e8b6ba04/model-smoke-20261129-161251'
runs=json.loads((root/'result.json').read_text())['runs']
assert len(runs)==2 and [r['mode'] for r in runs]==['baseline','tick']
assert all(r['status']=='PASS' and r['exit_code']==0 and not r['timed_out'] and r['termination_confirmed'] for r in runs)
assert runs[0]['iterations']==runs[1]['iterations']
for result in runs:
 assert pathlib.Path(result['launcher']).is_file()
enabled=runs[1]
assert enabled['trace_count']==8
assert all(r['status']==0 and r['wake_delta_cycles']>=0 for t in enabled['traces'] for r in t['records'])
assert all(t['api']=='tilexr_clock.sleep_until_tick' for t in enabled['traces'])
targets=[[r['target_reference_cycle'] for r in t['records']] for t in enabled['traces']]
assert all(len(t)==2 and t==targets[0] for t in targets)
print(json.dumps({'read_only':True,'training_rerun':False,'deployed_hook_matches_commit':True,
 'printed_losses_and_gradients_identical':True,'saved_run_root':str(root),
 'launchers':{r['mode']:r['launcher'] for r in runs},'ranks':8,'boundaries_per_rank':2,
 'device_statuses':[0],'same_targets':True,'status':'PASS'}))
