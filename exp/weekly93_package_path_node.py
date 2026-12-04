"""只读核对失败轮次的指定 AICPU 包加载记录和包搜索路径。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
CANN = Path('/home/c00996840/pkg/cann-9.3.0')
RUN_ID = 'dispatch-ab-ep64-weekly93-20261205_021739'
NAMES = ('Ascend-aicpu_legacy.tar.gz', 'aicpu_hccl.tar.gz', 'aicpu_hcomm.tar.gz', 'asccomm_aicpu.tar.gz')


def main():
    output = ROOT / 'run' / RUN_ID
    rank = json.loads((output / ('rank-' + str(FOCUS_RANK) + '.json')).read_text())
    assert rank['run_id'] == RUN_ID and rank['stage'] == 'construct_ep_buffer'
    pid = rank['pid']
    messages, scanned = [], []
    # 只匹配本轮 Host PID；每份日志最多读开头 4 MiB 和尾部 2 MiB。
    for level in ('debug', 'run'):
        paths = [] if globals().get('PACKAGE_MEMBERS_ONLY', False) else sorted(
            (Path('/root/ascend/log') / level / 'plog').glob('plog-' + str(pid) + '_*'))[-4:]
        for path in paths:
            with path.open('rb') as stream:
                raw = stream.read(4194304)
                if path.stat().st_size > len(raw):
                    stream.seek(max(len(raw), path.stat().st_size - 2097152))
                    raw += b'\n' + stream.read(2097152)
            scanned.append(path.name)
            for line in raw.decode(errors='replace').splitlines():
                relevant = any(name in line for name in NAMES) or bool(re.search(
                    r'LoadBinaryFromFile|GetKernelFilePath|(?:package|aicpu).*(?:[Pp]ath|/)', line))
                if relevant and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I):
                    messages.append(line[:400])
    messages = list(dict.fromkeys(messages))
    # 包名与包路径分开导出，避免被其他 dlopen 信息挤掉。
    package_messages = {name:[line for line in messages if name in line][-4:] for name in NAMES}
    path_messages = [line for line in messages if '/' in line and
        re.search(r'LoadBinaryFromFile|GetKernelFilePath|[Pp]ackage[Pp]ath|[Pp]ackage.*[Pp]ath|aicpu.*[Pp]ath', line)][:6]
    packages, seen = [], set()
    for base in (CANN, CANN / 'aarch64-linux', Path('/home/Ascend/cann-9.2.0'),
                 Path('/home/Ascend/cann-9.2.0/aarch64-linux')):
        for folder in ('opp/Ascend/aicpu', 'opp/built-in/op_impl/aicpu/kernel'):
            for name in NAMES:
                path = base / folder / name
                if not path.is_file():
                    continue
                if path.resolve() in seen:
                    continue
                seen.add(path.resolve())
                assert path.stat().st_size < 134217728
                data = path.read_bytes()
                packages.append(dict(path=str(path), realpath=str(path.resolve()), bytes=len(data),
                    sha256=hashlib.sha256(data).hexdigest(), gzip_header=data.startswith(b'\x1f\x8b'),
                    gzip_magic_offset_first_64k=data[:65536].find(b'\x1f\x8b\x08')))
                if globals().get('PACKAGE_MEMBERS_ONLY', False):
                    packages[-1]['contents'] = inspect_signed_aicpu(data)
    loader_literals = []
    for name in (() if globals().get('PACKAGE_MEMBERS_ONLY', False) else ('libtsdclient.so', 'libaicpu_processer.so')):
        path = CANN / 'lib64' / name
        if not path.is_file():
            continue
        p = subprocess.run(['strings', '-a', str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        assert p.returncode == 0, 'loader_strings_inspection_failed'
        selected = [line[:240] for line in p.stdout.decode(errors='replace').splitlines()
            if re.search(r'ASCEND_AICPU_PATH|ascend_package_load|(?:/[^ ]*)?(?:aicpu|package)[^ ]*(?:/|tar.gz)', line, re.I)
            and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
        loader_literals.append(dict(path=str(path.resolve()), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                    literals=list(dict.fromkeys(selected))[:10]))
    report = dict(status='passed', read_only=True, run_id=RUN_ID, rank=FOCUS_RANK, pid=pid,
        logs_scanned=scanned, package_messages=package_messages, path_messages=path_messages,
        package_candidates=packages, loader_literals=loader_literals, actual_device_binary_verified=False,
        npu_tests_run=False, processes_terminated=False)
    if globals().get('PACKAGE_MEMBERS_ONLY', False):
        report['devlib_libraries'] = [dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            for path in (CANN / 'aarch64-linux/devlib/device/libccl_kernel.so',
                Path('/home/Ascend/cann-9.2.0/aarch64-linux/devlib/device/libccl_kernel.so')) if path.is_file()]
        report['archive_inspection_complete'] = all(p['contents']['inspection_complete'] for p in packages)
    name = 'weekly93-package-member-inspection.json' if globals().get('PACKAGE_MEMBERS_ONLY', False) else 'weekly93-package-path-inspection.json'
    (output / name).write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == '__main__':
    main()
