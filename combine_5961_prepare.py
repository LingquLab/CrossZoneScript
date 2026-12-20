"""Prepare matching plain and instrumented snapshots on the requested .59/.61 pair."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import io
import json
import re
import sys
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_6364_trace_prepare as tracing
import combine_5961_environment as environment

HOSTS = ('7.248.102.59', '7.248.102.61')
REPORT = Path('combine-5961-prepared.json')


def build_program(host, revision, destination, instrumented):
    code = tracing.BUILD
    if not instrumented:
        for old, new in [('pooled_combine_trace', 'pooled_combine'),
                         ('export COMBINE_TRACE=1', 'export COMBINE_TRACE=0'),
                         ('trace-build', 'baseline-build')]:
            assert old in code
            code = code.replace(old, new)
    return ('host='+repr(host)+'\nrevision='+repr(revision)+
            '\ndestination='+repr(destination)+'\n'+code)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision = args['revision']
    assert re.fullmatch('[0-9a-f]{40}', revision)
    destination = '/home/cyj/DeepGEMM-Ascend-combine-'+revision[:12]+'-5961-lf'
    result = {'status': 'BLOCKED', 'hosts': list(HOSTS), 'revision': revision,
              'destination': destination, 'archive_eol': 'LF',
              'npu_launched': False, 'dependencies_installed': False}
    with ThreadPoolExecutor(max_workers=2) as pool:
        prerequisites = list(pool.map(environment.probe, HOSTS))
    result['environment'] = prerequisites
    libraries = {item.get('sdk', {}).get('sha256') for item in prerequisites}
    if not all(item.get('environment_ready') for item in prerequisites) or None in libraries or len(libraries) != 1:
        result['reason'] = 'ENVIRONMENT_NOT_READY_OR_SDK_MISMATCH'
        REPORT.write_text(json.dumps(result, indent=2), encoding='utf-8')
        compact = {key:value for key,value in result.items() if key != 'environment'}
        compact['environment'] = [{key:item.get(key) for key in
            ('host','environment_ready','error','arch','device_models','sdk','cann',
             'rootinfo','ports_free','msprof','profiler_options','occupancy','free_bytes')}
            for item in prerequisites]
        print(json.dumps(compact,sort_keys=True),file=sys.stderr)
        return 1
    deploy.HOSTS, deploy.REVISION, deploy.DESTINATION = HOSTS, revision, destination
    with contextlib.redirect_stdout(io.StringIO()):
        status = deploy.main()
    if status:
        raise RuntimeError('SOURCE_DEPLOYMENT_FAILED')

    def build_host(host):
        output = {}
        for mode in ('trace', 'baseline'):
            code = build_program(host, revision, destination, mode == 'trace')
            output[mode] = runner.remote_program(host, code, 'CZD_6364_TRACE_BUILD ', 500)
            if output[mode].get('status') != 'PASS':
                break
        return output

    with ThreadPoolExecutor(max_workers=2) as pool:
        built = list(pool.map(build_host, HOSTS))
    result['builds'] = [item.get('trace', {}) for item in built]
    result['baseline_builds'] = [item.get('baseline', {}) for item in built]
    ok = all(item.get(mode, {}).get('status') == 'PASS'
             for item in built for mode in ('trace', 'baseline'))
    if ok:
        ok = all(built[0][mode][name]['sha256'] == built[1][mode][name]['sha256']
                 for mode in ('trace', 'baseline')
                 for name in ('combine.o', 'combine_distributed_host'))
        libraries = {item[mode]['tilexr_library_sha256']
                     for item in built for mode in ('trace', 'baseline')}
        ok = ok and len(libraries) == 1
    result['status'] = 'PASS' if ok else 'FAIL'
    REPORT.write_text(json.dumps(result, indent=2), encoding='utf-8')
    compact = {key:value for key,value in result.items()
               if key not in ('builds', 'baseline_builds', 'environment')}
    compact['environment'] = [{key:item[key] for key in
                              ('host','environment_ready','arch','device_models','occupancy',
                               'cann','msprof','ports_free','free_bytes') if key in item}
                             for item in prerequisites]
    for mode, key in [('trace', 'builds'), ('baseline', 'baseline_builds')]:
        compact[mode] = [{name:item[name] for name in
                         ('host', 'status', 'exit_code', 'errors', 'build_dir',
                          'combine.o', 'combine_distributed_host', 'tilexr_library_sha256')
                         if name in item} for item in result[key]]
    print(json.dumps(compact, sort_keys=True), file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED', 'category':type(error).__name__,
                          'reason':str(error) if isinstance(error, deploy.StepFailure) else '',
                          'npu_launched':False}), file=sys.stderr)
        sys.exit(1)
