"""Run the full pinned EP64 BS4 FP32 pipeline on the SST server."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

here = Path(__file__).resolve().parent
root = here.parent
shared = root / 'ht_parallel_unified'
support = root / 'ht_t32_e2e'
sys.path[:0] = [str(support), str(root / 'alltoall')]
from green_auth import askpass_environment
from ssh_transport import HOST

options = json.loads(Path(sys.argv[2]).read_text()) if sys.argv[1:2] == ['--args-file'] else {}
poll_ab = options.get('poll_ab', False)
probe_v2 = bool(options.get('queue_probe_v2'))
queue_probe = bool(options.get('queue_probe')) or probe_v2
probe_name = 'rank10-probe-v2' if probe_v2 else 'rank10-probe'
profile = bool(options.get('profile')) or queue_probe
manifest_name = f'{probe_name}.json' if queue_probe else (
    'latest-profile.json' if profile else 'poll-ab.json' if poll_ab else 'identity.json')
identity = json.loads((here / manifest_name).read_text())
if profile:
    case = f"ht-multi-jetty-{identity['revision'][:8]}-ep64-bs4-fp32-profile"
    if queue_probe:
        case += '-rank10-cq-probe'
        if probe_v2:
            case += '-v2'
else:
    case = 'ht-multi-jetty-5aa7882e-ep64-bs4-fp32-poll-ab' if poll_ab else 'ht-multi-jetty-5aa7882e-ep64-bs4-fp32-run2'
entry = 'tilexr_ht_pipeline_sst'
timeout = 3600 if profile else 1800
prefix = (root / 'inter_server/run_mte_t4_remote.py').read_text().rsplit('if __name__ == ', 1)[0]
phase = (root / 'ht_four_stage/local_phases.py').read_text()
phase = phase.replace('"--timeout", "540"', f'"--timeout", "{timeout}"').replace(
    'timeout=600)', f'timeout={timeout + 90})')
if options.get('crash_evidence'):
    assert queue_probe
    source = '\n'.join((prefix, (here / 'crash_evidence.py').read_text(),
                        f'print(json.dumps(inspect_crash(MOUNT / {case!r}, {identity["kernel_sha256"]!r})))'))
elif options.get('return_tail'):
    source = '\n'.join((prefix, (here / 'tail_diagnose.py').read_text(),
                        f'inspect_return_tail(MOUNT / {case!r})'))
elif options.get('diagnose_cq'):
    source = '\n'.join((prefix, (here / 'cq_diagnose.py').read_text(),
                        f'case = MOUNT / {case!r}',
                        "print(json.dumps(audit(case), separators=(',', ':')))"))
elif options.get('status'):
    source = prefix + phase + f'''
case = MOUNT / {case!r}
result = summarize(case)
result['exists'] = case.is_dir()
record_path = case / 'run.json'
if record_path.is_file():
    record = json.loads(record_path.read_text())
    result['timing'] = {{key: record[key] for key in ('sst_wall_seconds', 'timeout_seconds', 'returncode')
                        if key in record}}
for name in ('sim.log', 'check.log', 'native-runner.log'):
    path = case / name
    if path.is_file():
        state = path.stat()
        result.setdefault('logs', {{}})[name] = {{'bytes': state.st_size, 'modified': state.st_mtime}}
if (case / 'sim.log').is_file():
    stamps = re.findall(rb'Sim: *([0-9]+)[^\\n]*WrCQEResp', (case / 'sim.log').read_bytes())
    result['last_cqe_stamp'] = int(stamps[-1]) if stamps else None
listing = subprocess.run(['docker', 'ps', '--no-trunc', '--format', '{{{{.Command}}}}'],
                         capture_output=True, timeout=15)
result['docker_check_exit'] = listing.returncode
needle = ('/work/inter-server-native/' + case.name + '/adapter/run.py').encode()
result['container_running'] = any(needle in row for row in listing.stdout.splitlines()) if not listing.returncode else None
for name in ('unified-result.json', 'phase-summary.json', 'stage-error.json'):
    if (case / name).exists():
        result[name] = json.loads((case / name).read_text())
print(json.dumps(result, separators=(',', ':')))
'''
else:
    object_name = f'{probe_name}.o.gz' if queue_probe else ('poll-ab.o.gz' if poll_ab or profile else 'pipeline.o.gz')
    data = (here / object_name).read_bytes()
    plans = (here / 'plans.zip').read_bytes()
    assert hashlib.sha256(gzip.decompress(data)).hexdigest() == identity['kernel_sha256']
    assert hashlib.sha256(plans).hexdigest() == identity['plans_sha256']
    fields = ('gather', 'gather_ready', 'partial', 'ready', 'local_ready', 'returned', 'completed', 'output', 'status')
    export_fields = fields + ('profile',) if profile else fields
    exports = (support / 'exports.py').read_text().replace(
        '("returned", "completed", "status", "output")', repr(fields)).replace(
        '{"returned", "completed", "status", "output"}', repr(set(export_fields)))
    if profile:
        loop = '        for name, target in row["exports"].items():'
        assert exports.count(loop) == 1
        exports = exports.replace(loop, loop + '\n            if name == "profile":\n                continue')
    checker = (shared / 'check.py').read_text().replace('reduce=(32,8,4)', 'reduce=(96,8,4)')
    request = dict(revision=identity['revision'], object=base64.b64encode(data).decode(),
                   plans=base64.b64encode(plans).decode(), plans_sha256=identity['plans_sha256'],
                   exports=exports, checker=checker, loader=(root / 'ht_shared_ready/loader.py').read_text())
    request['variant'] = identity.get('variant')
    request['profiling'] = profile
    request['queue_probe'] = queue_probe
    request['source_diff_sha256'] = identity.get('source_diff_sha256')
    prepare = (support / 'prepare.py').read_text().replace(
        '"tilexr_moonep_combine_ht_kernel"}', f'"{entry}"}}').replace('chip["block_dim"] == 16', 'chip["block_dim"] == 48')
    # The generated workload sizes the mapping from the candidate ELF.
    template_size_check = 'assert source.stat().st_size == len(binary)'
    assert prepare.count(template_size_check) == 1
    prepare = prepare.replace(template_size_check, 'assert hashlib.sha256(binary).hexdigest() == build["kernel_sha256"]')
    original_write = 'target.write_text(original.replace(old_entry, \'manifest["entry"] != \' + json.dumps(build["entry"])))'
    assert prepare.count(original_write) == 1
    prepare = prepare.replace(original_write,
        '''runner = original.replace(old_entry, 'manifest["entry"] != ' + json.dumps(build["entry"]))
            before = "            child = subprocess.Popen("
            after = "            code = child.wait(timeout=timeout)"
            assert runner.count(before) == runner.count(after) == 1
            runner = runner.replace(before, "            from time import monotonic\\n            sst_started = monotonic()\\n" + before)
            runner = runner.replace(after, after + "\\n            record['sst_wall_seconds'] = monotonic() - sst_started")
            compile(runner, '<timed-sst-adapter>', 'exec')
            target.write_text(runner)''')
    modules = {'config': (shared / 'config.py').read_text(), 'route': (shared / 'route.py').read_text(),
               'shared_fixture': (shared / 'fixture.py').read_text(),
               'runtime': (root / 'ht_tunable_workspace/runtime.py').read_text()}
    fixture = (here / 'fixture.py').read_text()
    fixture = fixture[fixture.index('ENTRY = '):]
    green = (shared / 'green.py').read_text().split('\ndef main(', 1)[0].replace('    import runtime\n','')
    green = green.replace('(native,runtime))', "(native,runtime),plans.read(f'{rank}/schedule'), PROFILE)")
    source = '\n'.join((
        prefix, prepare, phase,
        f'for name, body in {modules!r}.items():\n'
        '    module = type(sys)(name)\n'
        '    exec(compile(body, name, "exec"), module.__dict__)\n'
        '    globals()[name] = module\n',
        (root / 'ht_tunable_workspace/profile.py').read_text() if profile else '',
        fixture, f'CASE = {case!r}\nKERNEL_SHA256 = {identity["kernel_sha256"]!r}\n'
        f'TOKENS = 4\nHIDDEN = 128\nCHUNKS = 4\nPROFILE = {profile!r}\n', green,
        (here / 'cq_diagnose.py').read_text() if poll_ab else '',
        (here / 'queue_probe.py').read_text() if queue_probe else '',
        '''
from time import monotonic
import traceback

def run(request):
    case = MOUNT / CASE
    if case.exists():
        return {'case': CASE, 'status': 'existing_case', 'run_record': (case / 'run.json').exists()}
    try:
        support = MOUNT.parent / BUILD / 'source/tools/unitest/simulator/experiments/inter_server_send/sst'
        prepare(request, case, support)
        started = monotonic()
        result = execute_phase(case)
        result['runner_wall_seconds'] = round(monotonic() - started, 3)
        if (case / 'run.json').is_file():
            record = json.loads((case / 'run.json').read_text())
            if 'sst_wall_seconds' in record:
                result['sst_wall_seconds'] = round(record['sst_wall_seconds'], 3)
        if 'checked' not in result and (case / 'check.log').is_file():
            for line in (case / 'check.log').read_text(errors='replace').splitlines():
                if line.startswith('{"ranks":'):
                    result['checked'] = json.loads(line)
                    break
        result.update(revision=request['revision'], tokens=TOKENS, hidden=HIDDEN, chunks=CHUNKS,
                      blocks=BLOCKS, physical_qps_per_port=16, jetties_per_owner_per_port=1,
                      send_policy='Natural', local_source_first=False, profiling=request['profiling'])
        if request['variant']:
            result.update(variant=request['variant'], source_diff_sha256=request['source_diff_sha256'],
                          plans_sha256=request['plans_sha256'])
        if request['queue_probe'] and result.get('status') == 'sst_and_checker_passed':
            try:
                result['rank10_probe'] = summarize_queue_probe(case)
            except (AssertionError, KeyError, ValueError, OSError) as exc:
                frame = traceback.extract_tb(exc.__traceback__)[-1]
                result['rank10_probe_error'] = [type(exc).__name__, frame.name, frame.lineno]
        write_json(case / 'unified-result.json', result)
        if request['variant'] and not request['profiling']:
            try:
                counts = audit(case, KERNEL_SHA256)
                result['cq_analysis'] = {k: counts[k] for k in ('inventory', 'cq', 'by_chunk', 'missing_patterns')}
                write_json(case / 'unified-result.json', result)
            except (OSError, ValueError, AssertionError) as exc:
                result['cq_analysis_error'] = type(exc).__name__
        return result
    except Exception as exc:
        frames = traceback.extract_tb(exc.__traceback__)
        frame = frames[-1]
        report = dict(case=CASE, status='runner_error', error_type=type(exc).__name__,
                      function=frame.name, line=frame.lineno, kernel_sha256=KERNEL_SHA256)
        if case.is_dir():
            write_json(case / 'stage-error.json', report)
            (case / 'runner-exception.log').write_text(traceback.format_exc())
        return report
''',
        f"print(json.dumps(run({request!r}), separators=(',', ':')))"))

compile(source, '<multi-jetty-bs4>', 'exec')
if options.get('check_only'):
    print(json.dumps(dict(case=case, source_bytes=len(source), **identity)))
    raise SystemExit

ssh = ['ssh', '-T', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=10', '-o',
       'BatchMode=no', '-o', 'NumberOfPasswordPrompts=1', '-o',
       'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no', HOST, 'python3', '-']
with askpass_environment() as env:
    result = subprocess.run(ssh, input=source.encode(), env=env, capture_output=True,
                            timeout=360 if options.get('diagnose_cq') or options.get('return_tail')
                            else 90 if options.get('status') or options.get('crash_evidence') else timeout + 250)
if result.returncode:
    print(json.dumps({'ssh_exit': result.returncode, 'stderr_bytes': len(result.stderr)}))
else:
    print(json.dumps(json.loads(result.stdout), separators=(',', ':')))
