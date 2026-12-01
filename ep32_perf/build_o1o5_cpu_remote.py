"""Green Linux CPU-only single-candidate build reusing verified fresh CANN 9.3.0 SHMEM SDK."""
import pathlib, os, json, hashlib, subprocess, time, traceback, importlib.util, sys, uuid, ipaddress, resource

r = pathlib.Path(ROOT)
r.mkdir(parents=True, exist_ok=False)
(r / 'logs').mkdir()
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
assert hard >= 65536
resource.setrlimit(resource.RLIMIT_NOFILE, (65536, hard))

nonce = 'cpu-opt-' + uuid.uuid4().hex
status = {
    'status': 'CPU_BUILD_PREPARING',
    'root': str(r),
    'device_launch': False,
    'correctness_tested': False,
    'candidates': [],
    'commands': [],
}
phase = 'contract'


def save():
    (r / 'build-result.json').write_text(json.dumps(status, indent=2), encoding='utf-8')


def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()


clean = {
    k: v for k, v in os.environ.items()
    if k in ('HOME', 'USER', 'LOGNAME', 'LANG', 'TMPDIR',
             'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY',
             'https_proxy', 'http_proxy', 'no_proxy')
}
clean.update(
    PATH='/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
    LANG='C.UTF-8',
    GIT_TERMINAL_PROMPT='0',
    DEEPEP_CANN93_EXPERIMENT=nonce,
)

# Import unchanged audited OwnedSession pidfd implementation for own CPU subprocesses.
guard = pathlib.Path(BASE_GUARD)
assert sha(guard) == '31d90d6d40fa5d4fc886153bb7749eef62c0cc4c0065adfa65d84e0d5de7b4a4'
spec = importlib.util.spec_from_file_location('owned_build_guard', str(guard))
g = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = g
spec.loader.exec_module(g)


def event(kind, **values):
    with (r / 'build-ownership.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps({'event': kind, 'utc_epoch': time.time(), **values}) + '\n')


def run(label, argv, timeout=90, cwd=None, env=None):
    global phase
    phase = label
    log = r / 'logs' / (label + '.log')
    record = {'phase': label, 'argv': list(map(str, argv)), 'log': str(log), 'timeout': timeout}
    status['commands'].append(record)
    save()
    with log.open('wb') as stream:
        proc = subprocess.Popen(
            list(map(str, argv)), cwd=cwd, env=env or clean,
            stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        owner = g.OwnedSession(proc, nonce, event)
        record['root_identity'] = owner.root
        save()
        deadline = time.monotonic() + timeout
        while proc.poll() is None and time.monotonic() < deadline:
            owner.active()
            time.sleep(0.3)
        if proc.poll() is None:
            record['timeout_expired'] = True
            record['cleanup_confirmed'] = owner.stop(3)
            proc.wait(timeout=5)
            save()
            raise RuntimeError(label + ' timeout; own pidfd cleanup only')
        proc.wait()
        owned, unknown = owner.active()
        record['exit_code'] = proc.returncode
        record['cleanup_confirmed'] = owner.stop(3) if owned or unknown else True
        for identity, fd in owner.handles.values():
            os.close(fd)
        save()
        assert record['cleanup_confirmed'], label + ' own child cleanup unconfirmed'
        assert proc.returncode == 0, label + ' failed; see ' + str(log)
    return log.read_text(encoding='utf-8', errors='replace')


def query(repo, *args):
    return subprocess.check_output(
        ['git', '-C', str(repo), *args],
        env=clean, text=True, stderr=subprocess.DEVNULL, timeout=30,
    ).strip()


def protected():
    result = {}
    for name in ('/usr/local/Ascend/cann', '/usr/local/Ascend/ascend-toolkit/latest', '/etc/Ascend/ascend_cann_install.info'):
        p = pathlib.Path(name)
        result[name] = {
            'link': os.readlink(p) if p.is_symlink() else None,
            'sha256': sha(p) if p.is_file() else None,
        }
    return result


try:
    before = protected()
    status['protected_before'] = before
    base = pathlib.Path(SDK_BUILD_ROOT)
    baseline = json.loads((base / 'build-result.json').read_text(encoding='utf-8'))
    assert baseline['status'] == 'FRESH_CANN93_SHMEM_NATIVE_RUNTIME_CPU_PASS'
    assert baseline['CPU']['bundled_libraries'] == EXPECTED_LIBRARIES
    sdk = pathlib.Path(baseline['SHMEM_ROOT'])
    assert sdk.resolve().is_relative_to(base.resolve())
    sdk_manifest = json.loads((sdk / 'deepep-sdk.json').read_text(encoding='utf-8'))
    assert sdk_manifest['revision'] == PINS_DEPS['shmem'] and sdk_manifest['build']['cann_version'] == '9.3.0' and sdk_manifest['build']['source_patches'] == []
    for name, expected in EXPECTED_LIBRARIES.items():
        assert sha(sdk / 'lib' / name) == expected, name
    status['SDK'] = {
        'root': str(sdk),
        'manifest_sha256': sha(sdk / 'deepep-sdk.json'),
        'libraries': EXPECTED_LIBRARIES,
        'rebuilt_this_run': False,
        'reused_from_verified_all_source_CANN93_build': True,
    }

    raw = run('cann93-env', ['/bin/bash', '--noprofile', '--norc', '-c', 'source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null && env -0'], 30)
    env = dict(x.split('=', 1) for x in raw.split('\0') if '=' in x)
    for k in ('LD_PRELOAD', 'PYTHONPATH', 'SHMEM_ROOT', 'RANK', 'WORLD_SIZE', 'LOCAL_RANK', 'LOCAL_WORLD_SIZE', 'TORCHELASTIC_RUN_ID'):
        env.pop(k, None)
    cann = pathlib.Path('/usr/local/Ascend/cann-9.3.0')
    assert pathlib.Path(env['ASCEND_HOME_PATH']).resolve().is_relative_to(cann.resolve())
    tool = cann / 'tools/bisheng_compiler/bin/bisheng'
    assert sha(tool) == baseline['CPU']['device_compiler_sha256']
    env.update(
        SHMEM_ROOT=str(sdk),
        PIP_NO_INDEX='1',
        PIP_DISABLE_PIP_VERSION_CHECK='1',
        CCACHE_DISABLE='1',
        CMAKE_BUILD_PARALLEL_LEVEL='4',
        MAX_JOBS='4',
        DEEPEP_NPU_ARCH='Ascend950',
        DEEPEP_BUILD_TYPE='Release',
        DEEPEP_BUILD_MEGAMOE='OFF',
        DEEPEP_BUILD_EP_GMM_FUSED='OFF',
        DEEPEP_LL_REFERENCE_PROFILE='OFF',
        TORCH_DEVICE_BACKEND_AUTOLOAD='0',
        PYTHONDONTWRITEBYTECODE='1',
        DEEPEP_CANN93_EXPERIMENT=nonce,
    )
    for key in ('PATH', 'LD_LIBRARY_PATH', 'LIBRARY_PATH', 'CPATH', 'CPLUS_INCLUDE_PATH'):
        assert '/cann-9.2.' not in env.get(key, '') and '/92T101/' not in env.get(key, ''), key
    status['CANN'] = {'root': str(cann), 'bisheng_sha256': sha(tool), 'hcomm_sha256': sha(cann / 'lib64/libhcomm.so')}

    gids = []
    for hca in sorted(pathlib.Path('/sys/class/infiniband').glob('hrn5*')):
        port = hca / 'ports/1'
        ip = ipaddress.IPv6Address((port / 'gids/1').read_text(encoding='utf-8').strip())
        assert int(ip) and not ip.ipv4_mapped and not ip.is_link_local
        assert 'ACTIVE' in (port / 'state').read_text(encoding='utf-8')
        indices = []
        for q in (port / 'gids').iterdir():
            try:
                if ipaddress.IPv6Address(q.read_text(encoding='utf-8').strip()) == ip:
                    indices.append(int(q.name))
            except (OSError, ValueError):
                pass
        assert sorted(indices) == [1]
        gids.append({'HCA': hca.name, 'GID_index': 1, 'IPv6': str(ip)})
    assert len(gids) == 8 and len({x['IPv6'] for x in gids}) == 8
    status['GIDs'] = gids

    build_python = pathlib.Path(baseline['python'])
    assert build_python.resolve().is_file()
    cache_repo = r / 'native-source-objects.git'
    run('source-objects-init', ['git', 'init', '--bare', cache_repo], 30)

    label = LABEL
    rev = REVISION
    root = r / label
    root.mkdir()
    src = root / 'source'

    # Fetch exact commit (or fall back to branch ref if commit fetch is disallowed, still pinned to rev)
    fetch_target = REF if REF else rev
    if globals().get('SOURCE_BUNDLE'):
        run(label + '-bundle-verify', ['git', '--git-dir', cache_repo, 'bundle', 'verify', SOURCE_BUNDLE], 60)
        run(label + '-source-fetch', ['git', '--git-dir', cache_repo, 'fetch', SOURCE_BUNDLE, 'refs/heads/' + label], 180)
    else:
        run(label + '-source-fetch', [
            'git', '-c', 'http.version=HTTP/1.1', '-c', 'http.sslVerify=false',
            '--git-dir', cache_repo, 'fetch', '--no-tags', '--depth=16',
            REPOSITORY, fetch_target,
        ], 180)
    run(label + '-source-ref', ['git', '--git-dir', cache_repo, 'update-ref', 'refs/heads/candidate-' + label, rev], 30)
    run(label + '-source-clone', ['git', 'clone', '--quiet', '--no-hardlinks', '--no-checkout', cache_repo, src], 60)
    run(label + '-source-checkout', ['git', '-C', src, 'checkout', '--quiet', '--detach', rev], 45)
    assert query(src, 'rev-parse', '--show-toplevel') == str(src) and query(src, 'rev-parse', 'HEAD') == rev
    parent_sha = query(src, 'rev-parse', 'HEAD^')
    if globals().get('SOURCE_BUNDLE'):
        assert parent_sha == EXPECTED_ANCESTOR
    if EXPECTED_ANCESTOR:
        anc = subprocess.run(['git', '-C', str(src), 'merge-base', '--is-ancestor', EXPECTED_ANCESTOR, 'HEAD'], env=clean, timeout=30)
        assert anc.returncode == 0, 'Expected ancestor ' + EXPECTED_ANCESTOR + ' not found in HEAD history'

    identities = {}
    for name, pin in PINS_DEPS.items():
        assert query(src, 'ls-tree', 'HEAD', 'third-party/' + name).split()[2] == pin
        seed = base / 'source/third-party' / name
        assert pathlib.Path(query(seed, 'rev-parse', '--show-toplevel')).resolve() == seed.resolve()
        assert query(seed, 'rev-parse', 'HEAD') == pin and not query(seed, 'diff', 'HEAD', '--name-only')
        dest = src / 'third-party' / name
        run(label + '-' + name + '-clone', ['git', 'clone', '--quiet', '--no-hardlinks', '--no-checkout', seed, dest], 90)
        run(label + '-' + name + '-checkout', ['git', '-C', dest, 'checkout', '--quiet', '--detach', pin], 45)
        assert pathlib.Path(query(dest, 'rev-parse', '--show-toplevel')).resolve() == dest.resolve()
        assert query(dest, 'rev-parse', 'HEAD') == pin and not query(dest, 'status', '--porcelain', '--untracked-files=normal')
        identities[name] = {'revision': pin, 'source_seed': str(seed), 'checkout': str(dest)}

    assert not list(src.rglob('*.so')) and not list(src.rglob('*.o')) and not list(src.rglob('CMakeCache.txt')), 'Prebuilt artifact in new source'
    launcher_sha = sha(src / 'tests/elastic/test_ep_low_latency.py')
    if EXPECTED_LAUNCHER_SHA:
        assert launcher_sha == EXPECTED_LAUNCHER_SHA, 'Launcher SHA mismatch: ' + launcher_sha

    record = {
        'label': label, 'revision': rev, 'parent': parent_sha,
        'expected_ancestor': EXPECTED_ANCESTOR, 'launcher_sha256': launcher_sha,
        'source': str(src), 'submodules': identities, 'status': 'BUILDING', 'root': str(root),
    }
    status['candidates'].append(record)
    save()

    build_cache = root / 'build-jit-cache'
    build_cache.mkdir()
    build_env = dict(env, EP_JIT_CACHE_DIR=str(build_cache), CCACHE_DIR=str(root / 'disabled-ccache'))
    wheels = root / 'wheels'
    wheels.mkdir()
    run(label + '-native-wheel', [build_python, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-cache-dir', '--wheel-dir', wheels, '.'], 1200, cwd=src, env=build_env)
    wheel = list(wheels.glob('*.whl'))
    assert len(wheel) == 1

    runtime = root / 'runtime'
    runtime.mkdir()
    venv = runtime / 'env'
    run(label + '-runtime-venv', [build_python, '-m', 'venv', '--system-site-packages', venv], 90, env=build_env)
    python = venv / 'bin/python'
    run(label + '-install', [python, '-m', 'pip', 'install', '--no-index', '--no-deps', '--ignore-installed', wheel[0]], 90, cwd=runtime, env=build_env)

    probe_env = dict(
        build_env,
        OPT_CANDIDATE_ROOT=str(root),
        OPT_SDK_ROOT=str(sdk),
        OPT_BISHENG_SHA=sha(tool),
        OPT_EXPECTED_LIBRARIES=json.dumps(EXPECTED_LIBRARIES),
    )
    raw = run(label + '-cpu-runtime', [python, '-c', CPU_PROBE], 90, cwd=runtime, env=probe_env)
    cpu = json.loads(raw.splitlines()[-1])
    assert cpu['CPU_PASS'] and not cpu['NPU_initialized']

    record.update(
        status='FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS',
        wheel=str(wheel[0]),
        wheel_sha256=sha(wheel[0]),
        python=str(python),
        SHMEM_ROOT=str(sdk),
        CPU=cpu,
        JIT_cache_empty=not any(build_cache.iterdir()),
    )
    assert record['JIT_cache_empty'] and not query(src, 'diff', 'HEAD', '--name-only')
    command_files = []
    for q in src.rglob('compile_commands.json'):
        if q.stat().st_size < 32 * 1024 * 1024:
            command_files.append({'path': str(q), 'sha256': sha(q)})
    record['compile_command_files'] = command_files
    (root / 'build-result.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
    save()

    for name, expected in EXPECTED_LIBRARIES.items():
        assert sha(sdk / 'lib' / name) == expected
    status['protected_state_unchanged'] = protected() == before
    assert status['protected_state_unchanged']
    status['status'] = 'SINGLE_CANDIDATE_FRESH_CANN93_CPU_PASS'
except Exception as exc:
    status.update(status='CPU_BUILD_FAILED_NO_DEVICE', failed_phase=phase, error=type(exc).__name__ + ': ' + str(exc))
    (r / 'controller-error.txt').write_text(traceback.format_exc(), encoding='utf-8')
    if 'before' in globals():
        status['protected_state_unchanged'] = protected() == before
save()
print(json.dumps(status))
