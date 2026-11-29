"""Recheck saved evidence after correcting merged rank-output parsing; never rerun the workload."""
import json
import pathlib
import re

root=pathlib.Path.home()/'work/pangu_clock_sleepat/ma-0/47f1b856473949880f069f4931ef89dfeedfd85c'
run_dir=root/'probe-20261129-115342'
saved=json.loads((run_dir/'result.json').read_text())
log=(run_dir/'probe.log').read_text(errors='replace')
closed=sorted({int(rank) for rank in re.findall(r'CLOCK_PACER_CLOSED rank=(\d+)',log)})
traces=[json.loads(p.read_text()) for p in sorted(run_dir.glob('clock-rank*.json'))]
assert saved['exit_code']==0 and not saved['timed_out']
assert len(traces)==8 and sorted(t['rank'] for t in traces)==list(range(8))
targets=[[r['target_reference_cycle'] for r in t['records']] for t in traces]
assert all(len(t)==3 and t==targets[0] for t in targets)
assert all(not r['late'] and r['wake_delta_cycles']>=0 for t in traces for r in t['records'])
assert saved['hccl_correct'] and closed==list(range(8))
print(json.dumps({'read_only':True,'rechecked_status':'PASS','workload_rerun':False,
 'original_wrapper_status':saved['status'],'run_directory':str(run_dir),'closed_ranks':closed,
 'ranks':8,'boundaries':3,'same_targets':True,'hccl_correct':True,
 'native_commit':saved['native_commit'],'adapter_commit':saved['adapter_commit']}))
