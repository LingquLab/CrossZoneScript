"""Read the latest capture's coverage and device task fields without launching work."""
import collections
import json
import pathlib

root=pathlib.Path.home()/'work/pangu_pr228_clock/ma-2/deebdd77e64624c16719b6745fce90d7e8b6ba04'
captures=sorted(root.glob('model-profile-*'))
capture=captures[-1]
out={'read_only':True,'capture_root':str(capture),'modes':[]}
for mode in ('barrier','clock'):
 directory=capture/mode
 files=sorted((directory/'profiler').rglob('trace_view.json'))
 item={'mode':mode,'trace_count':len(files),'result_saved':(directory/'result.json').is_file()}
 if (directory/'result.json').is_file():
  result=json.loads((directory/'result.json').read_text())
  item['result']={k:result[k] for k in ('status','source_commit','exit_code','timed_out','termination_confirmed','iterations')}
 if files:
  p=files[0]
  obj=json.loads(p.read_text())
  events=obj['traceEvents'] if isinstance(obj,dict) else obj
  scopes=[e for e in events if str(e.get('name','')).startswith('alignment/interval/')]
  tasks=[e for e in events if e.get('ph')=='X' and e.get('args',{}).get('Task Type')]
  kernels=[e for e in tasks if str(e['args']['Task Type']).startswith('KERNEL_')]
  clocks=[e for e in tasks if 'SleepUntilTick' in e.get('name','')]
  sample=[]
  for scope in scopes:
   end=float(scope['ts'])+float(scope.get('dur',0))
   following=sorted((e for e in kernels if float(e['ts'])>=end),key=lambda e:float(e['ts']))[:5]
   sample.append({'scope':{k:scope[k] for k in ('name','ts','dur','pid','tid')},'following':following})
  item.update({'sample_trace':str(p),'event_count':len(events),'task_types':dict(collections.Counter(e['args']['Task Type'] for e in tasks)),
               'clock_tasks':clocks[:4],'first_tasks':tasks[:3],'boundary_samples':sample[:2]})
 out['modes'].append(item)
print(json.dumps(out))
