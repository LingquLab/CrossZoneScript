"""CPU preflight of the actual remote source, before any SSH or device action."""
import ast
import pathlib
from types import SimpleNamespace

TARGET = '/root/deepep-build-validation/probe-quant-fused-c93976d-baseline-perf-bs64-host79-20261206-v2/expert/group-BS64'
PARENT = '/root/deepep-build-validation/compact-sender-fusion-00c508b-parent-perf-bs32-host79-20261206-v1/expert/group-BS32/dispatch-state.json'

def validate(source, batch, mode):
    assert batch == 64 and mode == 'expert'
    tree = ast.parse(source)
    occupancy_checks = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.List):
            for i, item in enumerate(node.elts[:-1]):
                if isinstance(item, ast.Constant) and item.value == '--wait-timeout':
                    assert isinstance(node.elts[i+1], ast.Constant) and node.elts[i+1].value == '0', 'Occupancy polling forbidden'
                    occupancy_checks += 1
    assert occupancy_checks == 1
    assignments = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.setdefault(target.id, node.value)
    def value(name, env):
        return eval(compile(ast.Expression(assignments[name]), '<driver-contract>', 'eval'), {}, env)
    env = dict(pathlib=SimpleNamespace(Path=pathlib.PurePosixPath), MODE=mode, BATCH=batch)
    env['MATRIX'] = value('MATRIX', env)
    target = value('TARGET', env)
    assert str(target) == TARGET, 'BS64 target path drift'
    assert str(value('parent_perf', env)) == PARENT, 'Existing BS32 admission path drift'
    env.update(build={'python': '/cpu-test/python'}, R=target, testdir=pathlib.PurePosixPath('/cpu-test/tests'), B=batch,
               master=12345, shmem=23456, output=target/'outputs', name='cpu-contract')
    args = value('args', env)
    expected = {'--num-tokens':'64', '--num-max-tokens-per-rank':'256', '--num-processes':'16',
                '--hidden':'3584', '--num-topk':'8', '--num-experts':'384', '--dtype':'bf16',
                '--smooth':'expert', '--seed':'0', '--route':'normal', '--correctness-repeats':'3',
                '--clock-align-mode':'graph', '--clock-align-replays':'1', '--num-iters':'100',
                '--perf-tail':'50', '--warmup':'10', '--clock-align-interval-us':'200',
                '--clock-align-lead-us':'2000000', '--clock-align-calibration-windows':'4',
                '--clock-align-calibration-gap-secs':'20', '--clock-align-samples':'64',
                '--clock-align-graph-exp-prefix':'100'}
    for flag, expected_value in expected.items():
        assert args.count(flag) == 1 and args[args.index(flag)+1] == expected_value, 'Argument drift: '+flag
    assert all(flag in args for flag in ['--dispatch-only', '--clock-align'])
    assert '--skip-perf-test' not in args
    assert args[1] == str(target/'matrix-audit-runner/fused_c939_baseline64_perf_entry.py')
    return {'target':str(target), 'parent_admission':PARENT, 'num_tokens':batch}
