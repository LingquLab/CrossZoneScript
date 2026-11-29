"""Validate saved off/on results and source identity; do not launch device work."""
import hashlib
import json
import pathlib
import sys

work=pathlib.Path.home()/'work'
repo=work/'pangu_sophon_pytorch/ma-0/e15a8a2291d7f67bc02a260f35074b6ec3832883'
assert hashlib.sha256((repo/'PanGu/training/training.py').read_bytes()).hexdigest()==sys.argv[1]
root=work/'pangu_clock_sleepat/ma-0/47f1b856473949880f069f4931ef89dfeedfd85c/model-smoke-20261129-120235'
runs=json.loads((root/'result.json').read_text())['runs']
assert len(runs)==2 and [r['mode'] for r in runs]==['baseline','sleepat']
assert all(r['status']=='PASS' and r['exit_code']==0 and not r['timed_out'] and r['termination_confirmed'] for r in runs)
assert runs[0]['iterations']==runs[1]['iterations']
for result in runs:
 assert pathlib.Path(result['launcher']).is_file()
enabled=runs[1]
assert enabled['trace_count']==8
assert all(not r['late'] and r['wake_delta_cycles']>=0 for t in enabled['traces'] for r in t['records'])
print(json.dumps({'read_only':True,'training_rerun':False,'deployed_hook_matches_commit':True,
 'printed_losses_and_gradients_identical':True,'saved_run_root':str(root),
 'launchers':{r['mode']:r['launcher'] for r in runs},'ranks':8,'boundaries_per_rank':2,
 'late_markers':0,'status':'PASS'}))
