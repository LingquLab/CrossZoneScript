"""Inspect saved capture metadata and first trace structure; never rerun training."""
import collections
import json
import pathlib
import re

root=pathlib.Path.home()/'work/pangu_pr228_clock/ma-2/deebdd77e64624c16719b6745fce90d7e8b6ba04/model-profile-20261129-164536/barrier'
lines=(root/'supervisor.log').read_text(errors='replace').splitlines()
keys=('profile_ranks','profile_step_start','profile_step_end','profile_with_cpu','profile_level','profile_export_type','profile_async_analyze')
flags={key:[s.strip()[:500] for s in lines if re.search(r'\b'+key+r'\s+\.{2,}',s)][:2] for key in keys}
trace_path=next((root/'profiler').rglob('trace_view.json'))
obj=json.loads(trace_path.read_text())
events=obj['traceEvents'] if isinstance(obj,dict) else obj
scopes=[{k:e[k] for k in ('name','ph','ts','dur','pid','tid') if k in e} for e in events if str(e.get('name','')).startswith('alignment/')]
processes=[e for e in events if e.get('ph')=='M' and e.get('name')=='process_name']
categories=collections.Counter(str(e.get('cat')) for e in events)
sample_kernels=[{'name':e.get('name'),'cat':e.get('cat'),'pid':e.get('pid'),'tid':e.get('tid'),'ts':e.get('ts'),'dur':e.get('dur'),
                 'args_keys':list(e.get('args',{}))[:15]} for e in events if e.get('cat') in ('kernel','Kernel')][:5]
print(json.dumps({'read_only':True,'effective_flags':flags,'trace_top_keys':list(obj) if isinstance(obj,dict) else 'list',
 'baseTimeNanoseconds':obj.get('baseTimeNanoseconds') if isinstance(obj,dict) else None,'event_count':len(events),
 'categories':categories.most_common(12),'processes':processes[:15],'scopes':scopes,'sample_kernels':sample_kernels,
 'profiler_messages':[s[:700] for s in lines if re.search(r'profiler.*(?:error|warn|rank)|profile_ranks',s,re.I) and len(s)<1000][-10:]}))
