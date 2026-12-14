"""修复已确认的 EP32 Host mailbox 限制，并清理本任务挂载。"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys

import cleanup_image
import node_build

ROOT = Path('/home/cyj/combine32-compare')
RUNTIME = Path('/home/cyj/verified32-sentinel/run-image.sh')


def task_processes():
    found = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            command = (entry / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            cwd = str((entry / 'cwd').resolve())
        except OSError:
            continue
        if (cwd.startswith(str(ROOT) + '/sentinel') or cwd.startswith(str(ROOT) + '/original') or
                any(word in command for word in ('/recipe/bench.py', '/recipe/node_case.py', '/recipe/controller.py'))):
            found.append(int(entry.name))
    return found


def repair_runtime():
    assert not task_processes(), 'TASK_PROCESSES_STILL_RUNNING'
    pattern = re.compile(r'^(/home/cyj/verified32-sentinel/\.image-run\.[^/]+)(?:/|$)')
    stages = sorted({match.group(1) for line in Path('/proc/self/mountinfo').read_text().splitlines()
                     if (match := pattern.match(line.split()[4]))})
    for name in stages:
        stage = Path(name)
        assert stage.parent == cleanup_image.PARENT
        result = cleanup_image.cleanup(stage)
        print(json.dumps(dict(stale_image_cleanup=result)))
        assert result['after'] == 0, 'STALE_MOUNT_CLEANUP_FAILED'
        if stage.exists():
            shutil.rmtree(stage)
    text = RUNTIME.read_text()
    backup = RUNTIME.with_name('run-image-before-dynamic-cleanup.sh')
    marker = 'python3 /home/cyj/combine32-compare/recipe/cleanup_image.py "$stage"'
    if marker not in text:
        assert not backup.exists(), 'RUNTIME_BACKUP_EXISTS_WITHOUT_FIX'
        shutil.copy2(RUNTIME, backup)
        start = re.search(r'^cleanup\(\)\s*\{', text, flags=re.M)
        assert start, 'CLEANUP_FUNCTION_NOT_FOUND'
        end = text.index('\n}', start.start()) + 2
        replacement = '''cleanup() {
    local status=$?
    if python3 /home/cyj/combine32-compare/recipe/cleanup_image.py "$stage"; then
        rm -rf -- "$stage"
    else
        printf 'IMAGE_CLEANUP_FAILED %s\\n' "$stage" >&2
        if [[ "$status" == 0 ]]; then status=1; fi
    fi
    return "$status"
}'''
        text = text[:start.start()] + replacement + text[end:]
        checked = sp.run(['bash', '-n'], input=text, text=True, capture_output=True)
        assert checked.returncode == 0, 'RUNTIME_SYNTAX_ERROR'
        RUNTIME.write_text(text)
    assert marker in RUNTIME.read_text()


def repair_clock(variant):
    source = ROOT / variant
    manifest = source / 'ep32-build-source.json'
    saved = json.loads(manifest.read_text())
    assert all(node_build.digest(source / name) == value for name, value in saved['kernel_sha256'].items())
    path = source / 'csrc/apis/tilexr_clock.hpp'
    text = path.read_text()
    old = '(world == 8 || world == 16)' if variant == 'sentinel' else 'world == 16 &&'
    new = '(world == 8 || world == 16 || world == 32)' if variant == 'sentinel' else '(world == 16 || world == 32) &&'
    if new not in text:
        text = node_build.change(text, old, new)
        path.write_text(text)
    saved['local_host_changes'] = sorted(set(saved['local_host_changes'] + ['EP32 borrowed clock mailbox guard']))
    manifest.write_text(json.dumps(saved, indent=2))
    log = ROOT / 'logs' / (variant + '-build.log')
    old_log = ROOT / 'logs' / (variant + '-build-before-clock32.log')
    if log.exists() and not old_log.exists():
        shutil.copy2(log, old_log)
    assert node_build.run_build(variant, source), 'CLOCK_HOST_REBUILD_FAILED_' + variant
    assert all(node_build.digest(source / name) == value for name, value in saved['kernel_sha256'].items())


def main():
    repair_runtime()
    for variant in ('sentinel', 'original'):
        repair_clock(variant)
    log = ROOT / 'logs/cleanup-recovery-smoke.log'
    with log.open('w') as output:
        r = sp.run(['bash', str(RUNTIME), '/bin/true'], stdout=output, stderr=sp.STDOUT, timeout=30)
    assert r.returncode == 0, 'IMAGE_CLEANUP_SMOKE_FAILED'
    remaining = sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    assert remaining == 0 and not task_processes(), 'RECOVERY_NOT_COMPLETE'
    print('CLOCK32_HOST_FIX_READY KERNELS_UNCHANGED TEMPORARY_MOUNTS_0 TASK_PROCESSES_0')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('CLOCK32_REPAIR_FAILED', type(error).__name__, str(error)[:180])
        sys.exit(1)
