"""Inspect installed profiler signatures and previous trace inventory; no NPU initialization."""
import inspect
import json
import pathlib
import shutil

import torch
import torch_npu

prof=torch_npu.profiler
signatures={name:str(inspect.signature(getattr(prof,name))) for name in
            ('profile','schedule','tensorboard_trace_handler','_ExperimentalConfig')}
root=pathlib.Path.home()/'work/pangu_pr228_clock/ma-2/deebdd77e64624c16719b6745fce90d7e8b6ba04'
print(json.dumps({'read_only':True,'torch_version':torch.__version__,'torch_npu_version':torch_npu.__version__,
 'profiler_signatures':signatures,'activities':[str(x) for x in (prof.ProfilerActivity.CPU,prof.ProfilerActivity.NPU)],
 'profile_methods':[n for n in ('start','stop','step','export_chrome_trace') if hasattr(prof.profile,n)],
 'msprof':shutil.which('msprof'),'existing_trace_count':sum(1 for p in root.rglob('trace_view.json'))}))
