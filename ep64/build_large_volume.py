import json
from pathlib import Path
import shlex
import subprocess
import sys

from deploy_build import PREPARE
from preflight import Gateway


SELECT_VOLUME = r'''
import json
import os
from pathlib import Path
import shutil
import tempfile

rows = []
for name in ('/runtime', '/workspace', '/var/tmp', '/tmp'):
    path = Path(name)
    try:
        stats = os.statvfs(path)
        row = {'path':name, 'free_bytes':stats.f_bavail * stats.f_frsize, 'free_inodes':stats.f_favail, 'writable':False}
        if not (stats.f_flag & os.ST_RDONLY):
            try:
                with tempfile.TemporaryFile(dir=path) as probe:
                    probe.write(b'EP64_T4')
                    probe.flush()
                row['writable'] = True
            except OSError:
                pass
        rows.append(row)
    except OSError:
        rows.append({'path':name, 'writable':False})
candidates = [row for row in rows if row['writable'] and row.get('free_bytes', 0) >= 1024**3 and row.get('free_inodes', 0) >= 10000]
assert candidates, 'NO_WRITABLE_BUILD_VOLUME ' + json.dumps(rows)
selected = max(candidates, key=lambda row:row['free_bytes'])
root = Path(selected['path']) / 'tilexr-t4-bd222c03'
root.mkdir(exist_ok=True)
old = Path('/tmp/tilexr-t4-bd222c03')
if old.exists() and old != root:
    manifest = json.loads((old / 'SOURCE_MANIFEST.json').read_text())
    assert manifest.get('revision') == 'd8569c6d2795211c192bb86f06045c24c54145c8', 'OLD_BUILD_OWNERSHIP_UNCONFIRMED'
    active = []
    for process in Path('/proc').iterdir():
        if not process.name.isdigit():
            continue
        try:
            args = (process / 'cmdline').read_bytes().split(b'\x00')
            executable = Path(os.fsdecode(args[0])).name
            cwd = str((process / 'cwd').resolve())
            if executable in ('cmake', 'make', 'gmake', 'ccec', 'cc1plus', 'clang', 'clang++', 'bisheng', 'ld') and (str(old) in cwd or any(str(old).encode() in arg for arg in args)):
                active.append(process.name)
        except OSError:
            continue
    assert not active, 'PREVIOUS_BUILD_STILL_RUNNING'
    if (old / 'build.log').is_file():
        shutil.copy2(old / 'build.log', root / 'failed-tmp-build.log')
    shutil.rmtree(old)
for child in ('compiler-tmp', 'compiler-cache'):
    (root / child).mkdir(exist_ok=True)
report = {'selected_root':str(root), 'volumes':rows}
(root / 'volume-selection.json').write_text(json.dumps(report))
print(json.dumps(report))
'''


def main():
    state = Path.cwd() / 'ep64-t4'
    with Gateway() as gateway:
        command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', SELECT_VOLUME])
        inspection = gateway.run('7.248.102.57', command, timeout=60)
        (state / 'volume-selection.stdout').write_bytes(inspection.stdout)
        (state / 'volume-selection.stderr').write_bytes(inspection.stderr)
        if inspection.returncode:
            sys.exit('BUILD_VOLUME_SELECTION_FAILED\n' + inspection.stderr.decode('utf-8', 'replace')[-2600:])
        selection = json.loads(inspection.stdout)
        root = selection['selected_root']
        assert root in [base + '/tilexr-t4-bd222c03' for base in ('/runtime', '/workspace', '/var/tmp', '/tmp')]
        script = PREPARE.replace('/share/tilexr-t4-bd222c03', root)
        script = script.replace("archive = root / 'source.tar.gz'", "archive = Path('/share/tilexr-t4-bd222c03/source.tar.gz')", 1)
        script = script.replace('export TILEXR_SOC_NAME=Ascend950', 'export TILEXR_SOC_NAME=Ascend950\nexport TMPDIR=' + root + '/compiler-tmp\nexport TMP="$TMPDIR" TEMP="$TMPDIR"\nexport XDG_CACHE_HOME=' + root + '/compiler-cache', 1)
        compile(script, '<build-large-volume>', 'exec')
        command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', script])
        try:
            result = gateway.run('7.248.102.57', command, timeout=655)
        except subprocess.TimeoutExpired:
            sys.exit('BUILD_STATE_REQUIRES_CHECK')
    (state / 'large-volume-build.stdout').write_bytes(result.stdout)
    (state / 'large-volume-build.stderr').write_bytes(result.stderr)
    if result.returncode:
        sys.exit('LARGE_VOLUME_BUILD_FAILED\n' + result.stderr.decode('utf-8', 'replace')[-2800:])
    report = json.loads(result.stdout)
    assert report['result'] == 'CPU_BUILD_OK'
    (state / 'successful-build.json').write_text(json.dumps(report), encoding='utf-8')
    print(json.dumps({**report, 'volume':selection}))


if __name__ == '__main__':
    main()
