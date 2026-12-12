"""在57确认镜像修复完成后，切换Clos设备配置并执行共享CPU构建。"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from session_ssh import SessionSSH


WAIT_FOR_REPAIR = """
import json
from pathlib import Path
import time

root = Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212')
checkpoint = root / 'image-package-anchored-v2-state.json'
deadline = time.monotonic() + 3300
stage = 'pending'
while time.monotonic() < deadline:
    if checkpoint.is_file():
        record = json.loads(checkpoint.read_text())
        stage = record['stage']
        if stage == 'failed':
            raise RuntimeError('rootfs repair failed; see image-package-anchored-v2-state.json')
        if stage == 'repaired_rootfs_activated':
            probe = json.loads((root / 'rootfs-repair-probe.json').read_text())
            assert probe['headers'] and probe['format_compile_rc'] == 0
            assert record['cleanup']['ram_removed']
            assert Path(record['rootfs']) == root / 'image-rootfs'
            print(json.dumps(dict(rootfs_repair=stage, format_compile_rc=0)))
            break
    time.sleep(10)
else:
    raise TimeoutError('rootfs repair still at ' + stage)
"""

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True)
    args = parser.parse_args()
    folder = Path(__file__).parent
    host = '7.248.102.57'
    with SessionSSH(args.args_file.parent / 'clos-ssh-logs') as ssh:
        ssh.run(host, WAIT_FOR_REPAIR, 'wait-for-repair', timeout=3350)
        prepared = ssh.run(host, (folder/'prepare_oci_node.py').read_text(encoding='utf-8'),
                           'prepare-clos-oci', timeout=300, args=['clos', host])
        devices = prepared['transport_devices']
        assert prepared['host'] == host and prepared['metadata']['npu_count'] == 8
        assert devices['ummu'] and devices['uburma_count'] and not devices['ib_nodes']
        print(json.dumps(dict(container=prepared['container'], transport=devices)), flush=True)
    subprocess.run([sys.executable, str(folder/'prepare_cpu.py'), '--args-file', str(args.args_file)],
                   check=True, timeout=8600)

if __name__ == '__main__':
    main()
