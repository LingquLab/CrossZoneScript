#!/usr/bin/env python3
"""远端独立目录的准备、编译和分阶段入口；绝不修改生产源码或复用失败队列。"""
import base64
import hashlib
import json
import os
import pathlib
import re
import runpy
import shutil
import socket
import subprocess
import sys
import time

EXPECTED = {
    'contract.h': '5c5de1f26698a0303174e63a5d6a64b64544feb21a99b5721c48a4b3194079fe',
    'kernel.cpp': '2c4b21fc508bfd6065fc9456961e3a0a6c047080be717976ed7128dbe453b19a',
    'round_robin.h': 'f2bd0bd37de622db062f2569576decc447f74298faadb83d6e742b28a24313da',
    'validate.h': '61cdc3e2d86718544e326893a52f8071bfd9f81c52edf521f96935ea32d83bde',
    'include/tilexr/comm/sdma/device/batch.h': '82a265fc065b032d210f1d376d42140feead0d8f130b238067126a193232dc92',
    'include/tilexr/comm/sdma/device/a5.h': '1d7e4530267b162183e940dde9e49943150873a808c4d70556e9b384be21e8e4',
    'include/tilexr/comm/sdma/device/api.h': 'ee3801dbb1d5bf39bf900fc11b4f7175de0e28437f58be4f42f92eb5f5cd022a',
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + '\n')


def live(p):
    rows = []
    for proc in pathlib.Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if (proc / 'cwd').resolve() != p:
                continue
            cmd = (proc / 'cmdline').read_bytes().decode(errors='replace').replace('\0', ' ')
            if any(t in cmd for t in ('/host ', 'runner.py')):
                rows.append({'pid': int(proc.name), 'command': cmd[:350]})
        except OSError:
            pass
    return rows


def build(p, root):
    old = root / 'batch-sweep-200k'
    source = pathlib.Path('/home/ma-user/work/h30059441/code/a5-sdma-3e5db351')
    commands = [(label, [arg.replace(str(old), str(p)) for arg in args])
                for label, args in json.loads((old / 'BUILD_COMMANDS.json').read_text())]
    # 新源码不改写任务类型；按已验证的纯 Vec 编译路径显式选择目标。
    for i, (label, cmd) in enumerate(commands):
        if label == 'kernel-build':
            includes = [x for x in cmd if x.startswith('-I')]
            commands[i] = (label, [cmd[0], '-xcce', '--cce-aicore-only',
                '--cce-aicore-arch=dav-c310-vec', '-DCATLASS_ARCH=3510', '-O2', '-std=gnu++17',
                '-mllvm', '-cce-aicore-stack-size=0x8000',
                '-mllvm', '-cce-aicore-function-stack-size=0x8000',
                '-mllvm', '-cce-aicore-dcci-insert-for-scalar=false',
                '-DTILEXR_HAVE_PTO_SDMA=1', *includes,
                '-MMD', '-MF', str(p / 'kernel.d'), '-c', str(p / 'kernel.cpp'),
                '-o', str(p / 'kernel.o')])
    for name in ('BUILD_COMMANDS.json', 'kernel-build.log', 'kernel-link.log', 'host-build.log'):
        original = p / name
        retained = p / (name + '.first-attempt')
        if original.is_file() and not retained.exists():
            shutil.copy2(original, retained)
    save(p / 'BUILD_COMMANDS.json', commands)
    for label, cmd in commands:
        with (p / (label + '.log')).open('w') as out:
            r = subprocess.run(cmd, cwd=p, stdout=out, stderr=subprocess.STDOUT, timeout=160)
        print(json.dumps({'build_step': label, 'exit_code': r.returncode}), flush=True)
        if r.returncode:
            lines = (p / (label + '.log')).read_text(errors='replace').splitlines()
            errors = [s for s in lines if any(t in s.lower() for t in
                      ('error:', 'fatal', 'undefined reference', 'cannot find', 'unknown argument'))]
            print(json.dumps({'bounded_errors': (errors or lines[-8:])[:8]}, ensure_ascii=True), flush=True)
            raise RuntimeError('Compile failed: ' + label)
    deps = (p / 'kernel.d').read_text()
    for name in EXPECTED:
        if name != 'validate.h':
            assert str(p / name) in deps, 'Missing compiler dependency: ' + name
    syms = subprocess.run(['readelf', '-Ws', str(p / 'kernel.bin')],
                          capture_output=True, text=True, check=True)
    (p / 'kernel-symbols.log').write_text(syms.stdout + syms.stderr)
    assert all(re.search(r'\b' + name + r'\b', syms.stdout) for name in ('rr32_warm', 'rr32_main'))
    r = subprocess.run(['ldd', str(p / 'host')], capture_output=True, text=True, check=True)
    assert 'not found' not in r.stdout and '/devlib/' not in r.stdout
    assert '/usr/local/Ascend/driver/lib64/driver/libascend_hal.so' in r.stdout
    (p / 'build-ldd.log').write_text(r.stdout)
    external = [source / n for n in ('src/comm/sdma/tilexr_sdma_a5_backend.cpp',
                'src/comm/sdma/tilexr_sdma_a5_backend.h', 'src/comm/sdma/tilexr_sdma_a5_cleanup.h',
                'include/tilexr/comm/args.h', 'include/tilexr/comm/sdma/a5_types.h')]
    for line in r.stdout.splitlines():
        if any(line.strip().startswith(x + ' ') for x in ('libascendcl.so', 'libruntime.so', 'libascend_hal.so')):
            external.append(pathlib.Path(line.split('=>', 1)[1].split()[0]).resolve())
    files = sorted(set(EXPECTED) | {'host.cpp', 'runner.py', 'remote.py', 'host', 'kernel.bin',
                                 'BUILD_COMMANDS.json', 'PLAN.json', 'input-manifest.json'})
    proof = {'files': {name: sha(p / name) for name in files},
             'external_inputs': {str(f): sha(f) for f in external}}
    save(p / 'execution-provenance.json', proof)
    (p / 'provenance.sha256').write_text(''.join(h + '  ' + str(p / n) + '\n'
                                               for n, h in proof['files'].items()))
    print(json.dumps({'build_verified': True, 'source_sha256': {n: sha(p / n) for n in EXPECTED},
                      'artifact_sha256': {n: sha(p / n) for n in ('host', 'kernel.bin')},
                      'provenance_sha256': sha(p / 'execution-provenance.json'),
                      'kernel_entry_symbols': [s.strip() for s in syms.stdout.splitlines()
                                               if re.search(r'\brr32_(warm|main)\b', s)],
                      'no_device_task_launched': True}), flush=True)


def main(config, assets):
    assert socket.gethostname() == 'notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
    root = pathlib.Path('/home/ma-user/work/h30059441/runs/a5-sdma-smallpacket-20261221')
    p = pathlib.Path(config['directory'])
    assert p.parent == root and p.name.startswith('rr32-51200-')
    assert not live(p), 'Own workload is already running; do not duplicate'
    phase = config['phase']
    cannlib = '/usr/local/Ascend/cann-9.2.T550/aarch64-linux/lib64'
    os.environ['LD_LIBRARY_PATH'] = cannlib + ':/usr/local/Ascend/driver/lib64/driver:' + os.environ.get('LD_LIBRARY_PATH', '')
    os.environ['PATH'] = '/usr/local/Ascend/cann-9.2.T550/bin:/usr/local/Ascend/cann-9.2.T550/tools/bisheng_compiler/bin:' + os.environ.get('PATH', '')
    if phase == 'prepare':
        assert not p.exists(), 'Existing target: inspect before reuse'
        for name, expected in EXPECTED.items():
            assert assets[name]['sha256'] == expected
            assert hashlib.sha256(base64.b64decode(assets[name]['data'])).hexdigest() == expected
        p.mkdir()
        for name, item in assets.items():
            rel = pathlib.PurePosixPath(name)
            assert not rel.is_absolute() and '..' not in rel.parts
            data = base64.b64decode(item['data'])
            assert hashlib.sha256(data).hexdigest() == item['sha256']
            dest = p / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        save(p / 'input-manifest.json', {n: a['sha256'] for n, a in assets.items()})
        plan = dict(total_requests=51200, channels=32, requests_per_channel=1600,
                    bytes=512, stride=4096, batch_total_sqes=128, window=2,
                    batches_per_channel=13, entries_per_channel=1613,
                    total_sqes=51616, total_doorbells=416, device=1, port=31537,
                    C1=dict(warm_workers=1, main_workers=[4, 8, 16, 32]),
                    C2=dict(main_workers=32, warm_workers=[1, 2, 4, 8, 32]),
                    repetitions=2, new_queues_each_process=True, prewarm='ON_ALL_ACTUAL_CHANNELS',
                    common_point_reused=True, source_files=EXPECTED,
                    software_overlap_not_physical_inflight=True,
                    original_sro_dro_unchanged=True, no_production_source_changed=True)
        save(p / 'PLAN.json', plan)
        build(p, root)
        return
    assert p.is_dir()
    assert all(sha(p / n) == h for n, h in EXPECTED.items())
    if phase == 'update_runner':
        assert not list(p.glob('*.exit.json')), 'Do not update runner after device work'
        proof = json.loads((p / 'execution-provenance.json').read_text())
        assert all(sha(p / n) == h for n, h in proof['files'].items())
        old_gate = p / 'warm1-main4-rep1.before-npu.log'
        retained_gate = p / 'gate110-original.before-npu.log'
        assert sha(old_gate) == '40a9807956b0ef46d2a641398898f6e9fe90927945908dc47237ff49383be0f4'
        if not retained_gate.exists():
            shutil.copy2(old_gate, retained_gate)
        for n in ('runner.py', 'remote.py', 'README.md'):
            backup = p / (n + '.before-inventory-update')
            if not backup.exists():
                shutil.copy2(p / n, backup)
            data = base64.b64decode(assets[n]['data'])
            assert hashlib.sha256(data).hexdigest() == assets[n]['sha256']
            (p / n).write_bytes(data)
        manifest = json.loads((p / 'input-manifest.json').read_text())
        manifest.update({n: assets[n]['sha256'] for n in ('runner.py', 'remote.py', 'README.md')})
        save(p / 'input-manifest.json', manifest)
        for n in ('runner.py', 'remote.py', 'README.md', 'input-manifest.json'):
            proof['files'][n] = sha(p / n)
        save(p / 'execution-provenance.json', proof)
        (p / 'provenance.sha256').write_text(''.join(h + '  ' + str(p / n) + '\n'
                                                  for n, h in proof['files'].items()))
        parsed = runpy.run_path(str(p / 'runner.py'))['inventory'](retained_gate.read_text(), 0)
        assert parsed['idle_devices'] == [] and all(x['state'] == 'busy' for x in parsed['cards'])
        assert parsed['cards'][1]['processes'][0]['pid'] == 2783591
        print(json.dumps({'runner_inventory_updated': True, 'retained_gate110_sha256': sha(retained_gate),
            'saved_gate110_recheck': parsed, 'artifact_sha256_unchanged':
            {n: sha(p / n) for n in ('host', 'kernel.bin')}, 'no_recompile': True,
            'no_device_work_launched': True, 'provenance_sha256': sha(p / 'execution-provenance.json')}), flush=True)
        return
    if phase == 'build':
        assert not list(p.glob('*.exit.json')), 'Do not rebuild after device work'
        for n in ('host.cpp', 'runner.py', 'remote.py'):
            data = base64.b64decode(assets[n]['data'])
            assert hashlib.sha256(data).hexdigest() == assets[n]['sha256']
            (p / n).write_bytes(data)
        manifest = json.loads((p / 'input-manifest.json').read_text())
        manifest.update({n: assets[n]['sha256'] for n in ('host.cpp', 'runner.py', 'remote.py')})
        save(p / 'input-manifest.json', manifest)
        build(p, root)
        return
    if phase == 'status':
        reports = {f.name: json.loads(f.read_text())['groups'] for f in p.glob('C?_RESULTS.json')}
        wait = json.loads((p / 'wait-state.json').read_text()) if (p / 'wait-state.json').exists() else None
        print(json.dumps(dict(reports=reports, wait_state=wait,
                              completed_cases=len(list(p.glob('*.validated.json'))), live_work=live(p))), flush=True)
        return
    assert phase in ('C1', 'C2')
    if config.get('wait') and (p / 'wait-state.json').exists():
        state = json.loads((p / 'wait-state.json').read_text())
        assert state['stage'] == phase
        deadline = state['next_check_epoch']
        assert deadline - time.time() <= 305
        print(json.dumps({'waiting_until': deadline, 'stage': phase}), flush=True)
        while time.time() < deadline:
            time.sleep(min(30, max(0, deadline - time.time())))
    r = subprocess.run([sys.executable, str(p / 'runner.py'), phase], cwd=p, timeout=900)
    print(json.dumps({'runner_rc': r.returncode, 'stage': phase}), flush=True)
    assert r.returncode == 0, 'Failed stage: stop without later work'
