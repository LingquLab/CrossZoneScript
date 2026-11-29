"""Read effective arguments and timing labels from the completed GQA run."""
import json
import pathlib
import re

run=pathlib.Path.home()/'work/pangu_validation/ma-0/8da52234-c88f-451d-95a1-fa33a978690b/gqa-smoke-20261128-204425'
lines=(run/'supervisor.log').read_text(errors='replace').splitlines()
keys=['enable_high_availability','enable_hbmfault_repair','timing_log_level','timing_log_option','barrier_with_L1_time',
      'profile','dynamic_profile','save','load','moe_token_dispatcher_type','overlap_grad_reduce','use_distributed_optimizer',
      'use_deter_comp','training_modality','stress_detect','enable_monitor','use_cpu_initialization','log_interval']
flags={}
for key in keys:
 pattern=re.compile(r'\b'+re.escape(key)+r'\s+\.{2,}\s*(.*?)\s*$')
 values=[]
 for line in lines:
  match=pattern.search(line)
  if match and match.group(1) not in values: values.append(match.group(1)[:150])
 if values: flags[key]=values[:3]
timers=[]
for line in lines:
 if re.search(r'\(ms\)|timers|time across ranks',line,re.I) and 'iteration' not in line and len(line)<1000:
  timers.append(line[:800])
print(json.dumps({'read_only':True,'validation_run':str(run),'effective_flags':flags,'timing_log_labels':timers[-8:]}))
