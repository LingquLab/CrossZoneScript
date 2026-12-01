"""Inspect timing-call order as AST metadata and profiler log timestamps without exporting source."""
import ast
import json
import pathlib
import re

commit = 'da39297137e81be147aa340584c98da7bb66b9d3'
repo = pathlib.Path.home() / 'work/pangu_sophon_pytorch/ma-2' / commit
capture = pathlib.Path.home() / 'work/pangu_pr228_clock/ma-2/deebdd77e64624c16719b6745fce90d7e8b6ba04/model-profile-20261129-165456/barrier'


def calls(function, predicate):
    result = []
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if predicate(name):
                result.append({'line': node.lineno, 'call': name,
                    'event_names': [value.value for value in node.args
                        if isinstance(value, ast.Constant) and isinstance(value.value, str)
                        and re.fullmatch(r'(?:on_|train_|step_|profiler)[A-Za-z0-9_]*', value.value)]})
    return sorted(result, key=lambda item: item['line'])


timer_tree = ast.parse((repo / 'PanGu/monitor/timers.py').read_text())
timers = []
for cls in timer_tree.body:
    if not isinstance(cls, ast.ClassDef):
        continue
    for function in cls.body:
        if isinstance(function, ast.FunctionDef) and function.name in ('start', 'stop', 'elapsed'):
            sequence = calls(function, lambda name: name.endswith('.synchronize') or name in ('torch.distributed.barrier',
                'torch.npu.synchronize', 'torch.cuda.synchronize', 'time.time', 'self.start', 'self.stop', 'self.reset'))
            if sequence:
                timers.append({'class': cls.name, 'method': function.name, 'calls': sequence})
callback_file = repo / 'PanGu/training/callback/common_plugin/perf_profiling_callback.py'
callback_tree = ast.parse(callback_file.read_text())
callbacks = []
for cls in callback_tree.body:
    if not isinstance(cls, ast.ClassDef):
        continue
    for function in cls.body:
        if isinstance(function, ast.FunctionDef):
            sequence = calls(function, lambda name: 'prof' in name.lower())
            if sequence:
                callbacks.append({'class': cls.name, 'method': function.name, 'line': function.lineno, 'calls': sequence})
loop_metadata = []
for path in (repo / 'PanGu/training').rglob('*.py'):
    tree = ast.parse(path.read_text())
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef) or function.name not in ('train_loop', 'train_step', 'training_log'):
            continue
        sequence = calls(function, lambda name: any(marker in name.lower()
            for marker in ('callback', 'training_log', 'train_step', 'profiler')))
        if sequence:
            loop_metadata.append({'file': path.relative_to(repo).as_posix(),
                                  'function': function.name, 'line': function.lineno, 'calls': sequence[:30]})
log_events = []
effective_flags = {}
for line in (capture / 'supervisor.log').read_text(errors='replace').splitlines():
    flag = re.search(r'^\s*(profile_async_analyze|profile_step_start|profile_step_end)\s+\.{2,}\s+(\w+)\s*$', line)
    if flag:
        effective_flags[flag.group(1)] = flag.group(2)
    timestamp = re.search(r'\[(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d+)?)\]', line)
    if not timestamp:
        continue
    iteration = re.search(r'\biteration\s+(\d+)\s*/\s*(\d+)', line)
    if iteration:
        log_events.append({'timestamp': timestamp.group(1), 'event': 'training_iteration_log',
                           'iteration': int(iteration.group(1))})
    elif re.search(r'profiler\.py|Start parsing profiling|profiling data.*(?:pars|analy)|(?:pars|analy).*profiling data', line, re.I):
        lower = line.lower()
        category = 'parse_start' if 'start pars' in lower else 'profiler_status'
        if any(marker in lower for marker in ('finish', 'complete', 'success', 'cost', 'end parsing')):
            category = 'parse_finish_or_timing'
        log_events.append({'timestamp': timestamp.group(1), 'event': category,
            'has_sync_mode': 'sync mode' in lower,
            'duration_numbers_seconds': re.findall(r'(\d+(?:\.\d+)?)\s*(?:seconds?|s)\b', lower)[:3]})
result = {'read_only': True, 'source_commit': commit, 'timer_call_order': timers,
          'profiler_callbacks': callbacks, 'training_call_order': loop_metadata,
          'profiler_log_events': log_events[:64], 'effective_flags': effective_flags,
          'device_work_launched': False}
(capture.parent / 'barrier_baseline_analysis_v1/timing_semantics.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
