import json
import pathlib
import re

root=pathlib.Path.home()/'work/pangu_clock_sleepat/ma-0/47f1b856473949880f069f4931ef89dfeedfd85c'
run_dir=sorted(root.glob('probe-*'))[-1]
traces=[]
for path in sorted(run_dir.glob('clock-rank*.json')):
 obj=json.loads(path.read_text())
 traces.append({'rank':obj['rank'],'frequency':obj['model']['cyclesPerSecond'],'calibration_rounds':obj['calibration_rounds'],
                'records':obj['records']})
lines=(run_dir/'probe.log').read_text(errors='replace').splitlines()
errors=[line[:1200] for line in lines if re.search(r'AssertionError|RuntimeError|failed with status|Traceback|broadcast|hccl',line,re.I)]
print(json.dumps({'read_only':True,'run_directory':str(run_dir),'traces':traces,'diagnostic_lines':errors[:20]}))
