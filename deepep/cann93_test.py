"""Run the latest pinned BS32 FP8 performance command with host-correct device GID headers."""
import concurrent.futures
import json
import pathlib
import shlex
import time

import cann93_config

cann93_config.configure()
from common import ARTIFACTS, BASE, HOSTS, SHA, emit, scp, ssh

RUN_NAME = "ubx_bs32_ep32_dcd2752_cann930_18"

GID_PREFLIGHT = '''    fix = json.loads((BASE / 'gid-fix.json').read_text())
    assert fix['base_revision'] == SHA and fix['gid_index'] in (1, 2)
    header = Path(fix['jit_header'])
    assert hashlib.sha256(header.read_bytes()).hexdigest() == fix['effective_header_sha256']
    expected = 'constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = ' + str(fix['gid_index']) + ';'
    assert header.read_text().count(expected) == 1
    assert not Path(fix['jit_cache']).exists(), 'fresh GID-specific JIT cache expected before first launch'
'''.replace("Path(", "pathlib.Path(")

JIT_AUDIT = '''    fix = json.loads((BASE / 'gid-fix.json').read_text())
    cache = pathlib.Path(fix['jit_cache']) / 'cache'
    compiled = []
    for entry in sorted(cache.glob('dispatch.*')):
        meta = entry / 'meta.json'
        binary = entry / 'kernel.o'
        if not meta.is_file() or not binary.is_file():
            continue
        info = json.loads(meta.read_text())
        assert fix['package'] in info['command'], 'JIT did not use the patched package include tree'
        compiled.append({'entry':str(entry),'binary_sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),'meta_sha256':hashlib.sha256(meta.read_bytes()).hexdigest()})
    assert len(compiled) == 1, 'expected one dispatch shape in the new JIT cache'
    assert hashlib.sha256(pathlib.Path(fix['jit_header']).read_bytes()).hexdigest() == fix['effective_header_sha256']
    report['gid_fix'] = fix
    report['compiled_dispatch'] = compiled
'''


def remote_code():
    template = pathlib.Path(__file__).with_name("baseline_remote_test.py").read_text(encoding="utf-8")
    code = template.replace("ubx_bs32_ep32_baseline_perf_03", RUN_NAME).replace("baseline-perf", "cann93-perf")
    code = code.replace("import argparse\n", "import argparse\nimport hashlib\nimport pathlib\n")
    code = code.replace("    assert head(REPO) == SHA\n", "    assert head(REPO) == SHA\n" + GID_PREFLIGHT)
    code = code.replace('    environment["PATH"] =', "    fix = json.loads((BASE / 'gid-fix.json').read_text())\n    environment['EP_JIT_CACHE_DIR'] = fix['jit_cache']\n    environment['EP_JIT_PRINT_COMPILER_COMMAND'] = '1'\n    environment[\"PATH\"] =")
    code = code.replace('    print(json.dumps(report), flush=True)', JIT_AUDIT + '    print(json.dumps(report), flush=True)')
    compile(code, "cann93_remote_perf.py", "exec")
    return code


def invoke(host, arguments, label, timeout):
    command = "source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1 && exec /root/miniconda3/envs/py311_zyq/bin/python " + shlex.quote(BASE + "/ops/cann93_remote_perf.py") + " " + arguments
    return ssh(host, "timeout " + str(timeout) + "s bash -c " + shlex.quote(command), label, timeout + 25)


def main():
    # Wait without stopping other users' jobs. Recheck again inside each launcher.
    from candidate_postreset_wait_test import inspect
    deadline = time.monotonic() + 420
    stable = 0
    while time.monotonic() < deadline:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(inspect, HOSTS))
        idle = all(x.get("ssh_exit") == 0 and x.get("query_exit") == 0 and x.get("idle_npu_ids") == list(range(16)) for x in reports)
        stable = stable + 1 if idle else 0
        if stable >= 3:
            break
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(15, remaining))
    emit({'phase': 'device-wait', 'all_idle': stable >= 3, 'hosts': reports})
    assert stable >= 3, "devices not idle within wait budget; no test launched"
    ARTIFACTS.mkdir(exist_ok=True, parents=True)
    script = ARTIFACTS / "cann93_remote_perf.py"
    script.write_text(remote_code(), encoding="utf-8")
    for host in HOSTS:
        suffix = host.rsplit(".", 1)[1]
        scp(host, script, BASE + "/ops/cann93_remote_perf.py", "cann93-upload-perf-" + suffix)
        report = json.loads(invoke(host, "preflight", "cann93-perf-preflight-" + suffix, 70).strip())
        assert report["ready"] and report["revision"] == SHA
        emit({"host": host, "expected_gid_index": cann93_config.GIDS[host], **report})

    def launch(item):
        node, host = item
        report = json.loads(invoke(host, "test --node " + str(node), "cann93-perf-test-" + str(node), 1010).strip())
        assert report["exit_code"] == 0 and report["revision"] == SHA
        assert report['gid_fix']['gid_index'] == cann93_config.GIDS[host]
        emit({"host": host, **report})
        return report

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(launch, enumerate(HOSTS)))
    emit({"test_passed": True, "base_revision": SHA, "local_change": "per-host SHMEM JIT doorbell GID constant", "host_gid_indices": cann93_config.GIDS, "hosts_completed": len(results), "world_size": 32, "B": 32, "dtype": "fp8", "tested_operations": ["dispatch"], "performance_tested": True})


if __name__ == "__main__":
    main()
