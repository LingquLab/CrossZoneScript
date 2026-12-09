"""Fetch pinned EP32 sources on green and build isolated .188/.79 roots without NPU cleanup."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    cfg = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revisions = cfg['revisions']
    assert len(revisions) == 2 and len(set(revisions)) == 2
    assert all(re.fullmatch('[0-9a-f]{40}', rev) for rev in revisions)
    namespace = Path('ep32-planning-' + revisions[1][:7]).resolve()
    namespace.mkdir(exist_ok=True)
    state_file = namespace / 'prepare-state.json'
    assert not state_file.exists(), 'Inspect retained preparation state before replaying'
    prior = json.loads(Path('single-prepare-state.json').read_text(encoding='utf-8'))
    assert prior['stage'] == 'build-finished'
    assert all(row.get('exit') == 0 for row in prior['results'])
    record = dict(stage='starting', revisions=revisions, namespace=str(namespace), builds=[])
    if cfg.get('reuse_preparation'):
        reuse = cfg['reuse_preparation']
        assert re.fullmatch(r'ep32-planning-[0-9a-f]{7}', reuse)
        saved = json.loads((Path(reuse) / 'prepare-state.json').read_text(encoding='utf-8'))
        assert saved['stage'] in ('FAILED', 'build-finished')
        baseline = saved['builds'][0]
        assert baseline['revision'] == revisions[0]
        assert set(baseline['hosts']) == {'90.90.93.188', '90.90.93.79'}
        assert len(baseline['results']) == 2 and all(r['exit'] == 0 for r in baseline['results'])
        record['builds'].append(baseline)
    work = Path(tempfile.mkdtemp(prefix='source-', dir=namespace))

    def save():
        state_file.write_text(json.dumps(record), encoding='utf-8')

    def command(label, argv, timeout, data=None):
        result = subprocess.run(argv, input=data, capture_output=True, timeout=timeout)
        (work / (label + '.stdout')).write_bytes(result.stdout)
        (work / (label + '.stderr')).write_bytes(result.stderr)
        assert result.returncode == 0, label + ' failed; read retained log'
        return result.stdout

    save()
    try:
        for revision in revisions[len(record['builds']):]:
            record['stage'] = 'fetch-' + revision[:7]
            save()
            repo = work / revision[:7]
            command('init-' + revision[:7], ['git', 'init', str(repo)], 15)
            command('fetch-' + revision[:7], ['git', '-C', str(repo), '-c', 'http.sslVerify=false',
                    'fetch', '--depth=1', 'https://github.com/LingquLab/TileXR.git', revision], 150)
            assert command('sha-' + revision[:7], ['git', '-C', str(repo), 'rev-parse', 'FETCH_HEAD'], 15).decode().strip() == revision
            archive = work / (revision[:7] + '.tar.gz')
            command('archive-' + revision[:7], ['git', '-C', str(repo), 'archive', '--format=tar.gz',
                    '-o', str(archive), revision, 'dispatch/dispatch-release'], 45)
            build = dict(revision=revision, hosts={})
            record['builds'].append(build)
            record['stage'] = 'deploy-' + revision[:7]
            save()
            for host in ('90.90.93.188', '90.90.93.79'):
                ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + host]
                root = command(host + '-mkdir-' + revision[:7], ssh + ['mktemp -d /root/ubx-ep32-plan-' + revision[:7] + '.XXXXXXXX'], 20).decode().strip()
                assert re.fullmatch('/root/ubx-ep32-plan-' + revision[:7] + r'\.[A-Za-z0-9]+', root)
                build['hosts'][host] = dict(root=root, dependency_root=prior['hosts'][host]['root'])
                save()
                command(host + '-upload-' + revision[:7], ['scp', '-o', 'BatchMode=yes', str(archive),
                        'root@' + host + ':' + root + '/operator.tar.gz'], 90)
            script = b'''set -eo pipefail
root=$1
deps=$2
cd "$root"
exec >operator-build.log 2>&1
test "$(cat "$deps/clock/.ubx-clock-revision")" = 3c7195b5fc8bc1584fcb05f891bc32d07e359dff
test -f "$deps/runtime-install/lib/libtile-comm.so" || test -f "$deps/runtime-install/lib64/libtile-comm.so"
for name in runtime-install clock clock-install; do ln -s "$deps/$name" "$name"; done
mkdir operator
tar -xzf operator.tar.gz -C operator
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S operator/dispatch/dispatch-release -B build -DCMAKE_BUILD_TYPE=Release -DUBX_BUILD_ASCEND=ON -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_BUILD_CLOCK_CALIBRATOR=ON -DUBX_CLOCK_TILEXR_SOURCE="$root/clock" -DUBX_CLOCK_TILEXR_INSTALL="$root/clock-install" -DTILEXR_INSTALL="$root/runtime-install"
cmake --build build -j4
'''
            record['stage'] = 'build-' + revision[:7]
            save()

            def run_build(host):
                roots = build['hosts'][host]
                result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                        'root@' + host, 'bash -s -- ' + roots['root'] + ' ' + roots['dependency_root']],
                        input=script, capture_output=True, timeout=650)
                label = host + '-build-' + revision[:7]
                (work / (label + '.stdout')).write_bytes(result.stdout)
                (work / (label + '.stderr')).write_bytes(result.stderr)
                row = dict(host=host, root=roots['root'], exit=result.returncode)
                if result.returncode:
                    diagnosis = "python3 -c 'import pathlib,re; p=pathlib.Path(\"" + roots['root'] + "/operator-build.log\"); print(\"\\n\".join([s for s in p.read_text(errors=\"replace\").splitlines() if re.search(r\"error:|fatal error|static assertion|Error\",s)][:6]))'"
                    out = subprocess.run(['ssh', '-o', 'BatchMode=yes', 'root@' + host, diagnosis], capture_output=True, timeout=20)
                    row['diagnostic'] = out.stdout.decode(errors='replace')[:1300]
                return row

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                build['results'] = list(pool.map(run_build, build['hosts']))
            save()
            assert all(row['exit'] == 0 for row in build['results']), 'CANN build failed; inspect diagnostics before changing or repeating'
        record['stage'] = 'build-finished'
        save()
    except Exception as error:
        record.update(stage='FAILED', error=str(error))
        save()
    report = dict(stage=record['stage'], namespace=str(namespace), builds=record['builds'])
    if 'error' in record:
        report['error'] = record['error']
    output = json.dumps(report, separators=(',', ':'))
    assert len(output.encode()) < 6000
    print(output)
    return 0 if record['stage'] == 'build-finished' else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(error=str(error)), separators=(',', ':')))
        raise SystemExit(1)
