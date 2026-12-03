"""Apply only a published Host/doc delta, incrementally build, and run once on 0/4."""
import csv
import hashlib
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

OLD = 'bdbaf8ceaf494dc6e30fa3211bc0968985a013ee'
NEW = '59ed61ed374a54e5c1921d191be8ad6e925ec18c'
BASE = pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1')
ROOT = pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1')
GATES = pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
KERNEL_SHA = '8e38729487c85117889f721a63f0c1c344d8061c8d78c9d5c48fdabf76016f13'
SMOOTH_SHA = '1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e'


def blob(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def main():
    data = globals().get('DELTA_ARCHIVE_BYTES')
    if data is None:
        data = sys.stdin.buffer.read()
    assert hashlib.sha256(data).hexdigest() == DELTA_SHA256
    ROOT.mkdir(exist_ok=False)
    receipt = ROOT / 'result.json'
    state = {'sha': NEW, 'previous_sha': OLD, 'host': '90.90.93.81', 'cann_version': '9.3.0',
             'devices': [0, 4], 'local_diagnostic': False, 'topology_groups': [[0,1,2,3],[4,5,6,7]],
             'status': 'PREPARING', 'experiment_launched': False, 'hccl_repeated': False,
             'device_reset': False, 'root': str(ROOT)}

    def save():
        receipt.write_text(json.dumps(state, indent=2))

    source = BASE / 'source'
    binary = source / 'build-quant-ablation/src/ep/tilexr_quant_mte_ablation'
    kernel = binary.with_name('tilexr_ep_quant_mte_ablation.o')
    native = ('set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\n'
              'unset ASCEND_RT_VISIBLE_DEVICES\n')
    try:
        previous = json.loads((BASE / 'build-result.json').read_text())
        assert previous['sha'] == OLD and previous['status'] == 'BUILD_PASS'
        assert hashlib.sha256(kernel.read_bytes()).hexdigest() == KERNEL_SHA
        kernel_mtime = kernel.stat().st_mtime_ns
        shutil.copy2(binary, ROOT / 'previous-host')
        state['previous_host_sha256'] = hashlib.sha256((ROOT / 'previous-host').read_bytes()).hexdigest()
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            manifest = json.load(archive.extractfile('manifest.json'))
            assert manifest['sha'] == NEW
            assert manifest['kernel_unchanged'] and manifest['dependency_pins_unchanged']
            authoritative = manifest.get('source_base_sha') == 'a482452e0d3374bf935cb5786ac04123d7547e23'
            if authoritative:
                prior = json.loads(pathlib.Path('/root/tilexr-build-validation/quant-mte-ad30f3c4f90b-native-peer-v1/result.json').read_text())
                assert prior['status'] == 'PASS' and prior['experiment_exit'] == 0
                assert prior['experiment_launched'] is True
                assert prior['sha'] == 'ad30f3c4f90b6de9de4537f13d9fff836d19e2f5'
                mismatches = []
                for item in manifest['base_files']:
                    target = source / item['path']
                    content = os.readlink(target).encode() if target.is_symlink() else target.read_bytes()
                    if blob(content) != item['blob']:
                        mismatches.append(item['path'])
                assert not mismatches, 'Outside six-file snapshot mismatch: ' + ','.join(mismatches[:4])
                state.pop('previous_sha', None)
                state['previous_source_sha'] = prior['sha']
                state['previous_compiled_artifact_sha'] = prior['sha']
                state['source_composition'] = {'base_sha': manifest['source_base_sha'], 'override_sha': NEW,
                    'exported_files': [{k: x[k] for k in ['path', 'new_blob', 'sha256']} for x in manifest['files']],
                    'full_change_set_from_base': manifest['full_change_set'], 'base_files_verified': len(manifest['base_files']),
                    'full_git_checkout_claimed': False}
            else:
                assert manifest['old_sha'] == OLD
            for item in manifest['files']:
                relative = pathlib.PurePosixPath(item['path'])
                assert not relative.is_absolute() and '..' not in relative.parts
                target = source / item['path']
                if not authoritative:
                    assert blob(target.read_bytes()) == item['old_blob'], 'Baseline source mismatch: ' + item['path']
                content = archive.extractfile('source/' + item['path']).read()
                assert blob(content) == item['new_blob']
                backup = ROOT / 'previous-source' / item['path']
                backup.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    shutil.copy2(target, backup)
                snapshot = ROOT / 'exact-candidate-files' / item['path']
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                snapshot.write_bytes(content)
                assert hashlib.sha256(content).hexdigest() == item.get('sha256', hashlib.sha256(content).hexdigest())
                if not target.exists() or target.read_bytes() != content:
                    temp = target.with_name(target.name + '.published-candidate.tmp')
                    temp.write_bytes(content)
                    os.replace(temp, target)
            (ROOT / 'source-delta-manifest.json').write_text(json.dumps(manifest, indent=2))
        state.update(stage='incremental-build', status='BUILD_RUNNING', source=str(source),
                     published_delta_files=[x['path'] for x in manifest['files']], reused_submodule_count=25)
        save()
        prefix = native + ('export TILEXR_CANN_HOME=' + shlex.quote(str(BASE / 'cann-view')) +
            '\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nsource scripts/common_env.sh\n')
        command = 'cmake --build build-quant-ablation --target tilexr_quant_mte_ablation -j8'
        with (ROOT / 'build.log').open('wb') as log:
            p = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', prefix + command],
                               cwd=source, stdout=log, stderr=subprocess.STDOUT, timeout=600)
        state.update(build_exit=p.returncode, build_command=command,
                     compiler_version=previous['compiler_version'])
        if p.returncode:
            text = (ROOT / 'build.log').read_text(errors='replace')
            state.update(status='BUILD_FAILED', first_errors=[s[:280] for s in text.splitlines()
                if re.search(r'fatal error:|error:|CMake Error|undefined reference', s)][:6])
            save()
            print(json.dumps(state))
            return
        assert hashlib.sha256(kernel.read_bytes()).hexdigest() == KERNEL_SHA
        state['kernel_reused_without_rebuild'] = kernel.stat().st_mtime_ns == kernel_mtime
        state['artifacts'] = [{'path': str(f), 'sha256': hashlib.sha256(f.read_bytes()).hexdigest()}
                              for f in [binary, kernel]]
        for item in manifest['files']:
            assert blob((source / item['path']).read_bytes()) == item['new_blob']
        state['candidate_source_matches_fixed_delta'] = True
        qual_path = GATES / 'hccl-qualification-host81-dev0-4-aiv-only.json'
        qual = json.loads(qual_path.read_text())
        assert qual['qualification_verified'] and qual['devices'] == [0,4] and qual['cann_version'] == '9.3.0'
        state['reused_hccl_qualification'] = str(qual_path)
        libs = list((source / 'build-quant-ablation').rglob('libtile-comm.so*'))
        state['tile_comm_artifacts'] = [{'path':str(f),'sha256':hashlib.sha256(f.read_bytes()).hexdigest()} for f in libs if f.is_file() and not f.is_symlink()][:3]
        linkcheck = subprocess.run(['/bin/bash','--noprofile','--norc','-c',native + 'ldd ' + shlex.quote(str(binary))], capture_output=True,text=True,timeout=20)
        (ROOT / 'loaded-libraries.log').write_text(linkcheck.stdout + linkcheck.stderr)
        assert linkcheck.returncode == 0
        match = re.search(r'libtile-comm\.so\s+=>\s+(\S+)',linkcheck.stdout)
        assert match, 'Could not establish actual libtile-comm resolution'
        loaded = pathlib.Path(match.group(1)).resolve()
        loaded_hash = hashlib.sha256(loaded.read_bytes()).hexdigest()
        assert loaded_hash in {item['sha256'] for item in state['tile_comm_artifacts']}, 'Resolved library differs from rebuilt tile-comm'
        assert loaded_hash != 'd87d7ff9b411d5412ad1b0493ded958dddac8d43e2bbf236260ad7165faa289c', 'Old pre-fix libtile-comm still resolved'
        state['resolved_tile_comm'] = {'path':str(loaded),'sha256':loaded_hash}
        smooth = GATES / 'smooth.fp32'
        assert hashlib.sha256(smooth.read_bytes()).hexdigest() == SMOOTH_SHA
        state['smooth_metadata'] = json.loads((GATES / 'smooth.metadata.json').read_text())
        checker = GATES / 'check_npu_status.py'
        assert hashlib.sha256(checker.read_bytes()).hexdigest() == '7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
        config = ROOT / 'env_list.json'
        config.write_text(json.dumps({'version': 1, 'defaults': {'devices': [0, 4],
            'probe_timeout_seconds': 15}, 'environments': [{'name': 'host81-native-peer-cross-group', 'ssh': 'local'}]}))
        p = subprocess.run(['/usr/bin/python3', str(checker), str(config), '--wait-timeout', '120', '--interval', '5'],
                           capture_output=True, text=True, timeout=135)
        (ROOT / 'prelaunch-occupancy.json').write_text(p.stdout)
        state['prelaunch_occupancy_exit'] = p.returncode
        if p.returncode != 0:
            state['status'] = 'NOT_RUN_UNAVAILABLE'
            save()
            print(json.dumps(state))
            return
        assert json.loads(p.stdout)['safe_to_use']
        argv = ['timeout', '--kill-after=10s', '300s', '/usr/local/Ascend/cann-9.3.0/tools/msopprof/bin/msopprof', '--aic-metrics=PipeTimeline', '--kernel-name=tilexr_ep_quant_mte_ablation', '--launch-count=1', '--launch-skip-before-match=5', '--warm-up=0', '--replay-mode=application', '--output='+str(ROOT/'mxfp8-raw'), str(binary), str(kernel), str(smooth), '0', '4', '--profile-mxfp8']
        state.update(status='RUNNING', stage='mxfp8-pipe-timeline', experiment_launched=True,
                     command=shlex.join(argv), warmups_per_case=5, samples_per_case=20)
        save()
        start = time.time()
        with (ROOT / 'experiment.stdout').open('wb') as out, (ROOT / 'experiment.stderr').open('wb') as err:
            p = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', native + 'exec ' + shlex.join(argv)],
                               cwd=ROOT, stdout=out, stderr=err, timeout=330)
        end = time.time()
        state['experiment_exit'] = p.returncode
        stdout = (ROOT / 'experiment.stdout').read_text(errors='replace')
        stderr = (ROOT / 'experiment.stderr').read_text(errors='replace')
        lines = [line for line in stdout.splitlines() if line.startswith(('mode,tokens,', 'mxfp8,', 'int8,'))]
        rows = list(csv.DictReader(io.StringIO('\n'.join(lines))))
        expected = {('mxfp8',128)}
        passed = p.returncode == 0 and len(rows) == 1 and {(r['mode'],int(r['tokens'])) for r in rows} == expected
        state.update(status='MXFP8_COLLECTED_NEEDS_SCHEMA' if passed else 'PROFILE_FAILED', csv=lines,
                     host_receive_assertions_passed=passed,
                     launch_diagnostics=[line for line in stderr.splitlines()
                                         if line.startswith(('diagnostic=', 'launch mode='))])
        if not passed:
            errors = [line for line in (stderr + '\n' + stdout).splitlines()
                      if re.search(r'error|fail|mismatch|exception|timeout', line, re.I)]
            state['first_errors'] = (errors or stderr.splitlines())[:6]
            state['mismatch_details'] = [line for line in stderr.splitlines() if 'mismatch' in line.lower()][:2]
        p = subprocess.run(['/usr/bin/python3', str(checker), str(config)], capture_output=True, text=True, timeout=45)
        (ROOT / 'post-occupancy.json').write_text(p.stdout)
        state['post_occupancy_exit'] = p.returncode
        state['profile_files'] = []
        state['trace_schemas'] = []
        for f in sorted((ROOT/'mxfp8-raw').rglob('*')):
            if not f.is_file(): continue
            if len(state['profile_files']) < 65:
                state['profile_files'].append({'path':str(f.relative_to(ROOT)),'bytes':f.stat().st_size})
            if f.suffix == '.json' and f.stat().st_size < 30000000 and len(state['trace_schemas']) < 10:
                try:
                    obj=json.loads(f.read_text())
                    events=obj.get('traceEvents',[]) if isinstance(obj,dict) else obj
                    row={'file':str(f.relative_to(ROOT)),'top_type':type(obj).__name__}
                    if isinstance(obj,dict): row['keys']=list(obj)[:12]
                    if isinstance(events,list):
                        row['event_count']=len(events)
                        row['examples']=events[:2]
                        row['names']=list(dict.fromkeys(str(e.get('name','')) for e in events if isinstance(e,dict)))[:20]
                    state['trace_schemas'].append(row)
                except (ValueError,UnicodeError): pass
        assert hashlib.sha256(smooth.read_bytes()).hexdigest() == SMOOTH_SHA
    except Exception as exc:
        state.update(status='STOPPED', error=type(exc).__name__ + ': ' + str(exc)[:240])
    save()
    report = dict(state)
    if 'source_composition' in report:
        report['source_composition'] = {k: v for k, v in report['source_composition'].items() if k != 'exported_files'}
    report['manifest'] = str(ROOT / 'source-delta-manifest.json')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
