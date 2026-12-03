"""只读采集本轮失败边界、指定卡进程、已安装接口定义和 HCCL 资格记录位置。"""

import base64
import json
from pathlib import Path
import re
import subprocess
import sys


def main(args):
    root = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe')
    saved = json.loads((root / args['failed_run_id'] / 'result.json').read_text())
    result = {'status': 'PASS', 'read_only': True, 'saved_status': saved['status'],
              'revision': saved['revision'], 'occupancy': [], 'rank_errors': []}
    for device in [7, 11, 14, 15]:
        probe = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                               capture_output=True, timeout=10)
        text = probe.stdout.decode(errors='replace')
        pids = re.findall(r'Process id\s*:\s*(\d+)', text, re.IGNORECASE)
        processes = []
        for pid in pids[:8]:
            ps = subprocess.run(['ps', '-p', pid, '-o', 'pid=,ppid=,user=,comm=,etime='], capture_output=True, timeout=5)
            processes.append(ps.stdout.decode(errors='replace').strip())
        result['occupancy'].append({'device': device, 'exit_code': probe.returncode,
                                    'evidence': text[:3500], 'processes': processes})
    for path in sorted((root / args['failed_run_id']).glob('case-*-rank-*.log')):
        text = path.read_text(errors='replace')
        lines = [line[:600] for line in text.splitlines() if re.search(
            r'IPC access path|IpcMem|207000|InitCommMem|InitRankLocal|ERROR|aclrtResetDevice|aclFinalize', line)]
        result['rank_errors'].append({'file': path.name, 'lines': lines[-9:]})
    cann = Path('/usr/local/Ascend/cann-9.2.T101')
    matches = []
    for folder in [cann / 'include', cann / 'aarch64-linux/include', cann / 'x86_64-linux/include',
                   cann / 'aarch64-linux/pkg_inc', cann / 'x86_64-linux/pkg_inc']:
        if not folder.is_dir():
            continue
        search = subprocess.run(['grep', '-R', '-n', '-E',
                                 r'207000|aclrtIpcMemSetAttr\(|ACL_RT_IPC_MEM_ATTR_ACCESS_LINK_UB_MULTI_PORT_PATH',
                                 str(folder)], capture_output=True, timeout=20)
        matches.extend(search.stdout.decode(errors='replace').splitlines()[:12])
    result['installed_header_matches'] = matches[:9]
    help_text = subprocess.run(['npu-smi', 'info', '-h'], capture_output=True, timeout=10).stdout.decode(errors='replace')
    result['link_counter_help'] = [line.strip() for line in help_text.splitlines() if re.search(
        r'\bub\b|hccs|bandwidth|port|link|sio', line, re.IGNORECASE)][:35]
    find = subprocess.run(['find', '/home/c00996840/ai', '/opt', '/usr/local/Ascend', '/root',
                           '-maxdepth', '6', '-type', 'f', '(', '-name', 'all_reduce_test', '-o',
                           '-name', 'reduce_test', '-o', '-iname', '*hccl*baseline*', '-o',
                           '-iname', '*hccl*result*', '-o', '-iname', '*hccl*.log', '-o',
                           '-iname', '*qualification*.json', ')'], capture_output=True, timeout=25)
    result['qualification_and_binary_paths'] = find.stdout.decode(errors='replace').splitlines()[:65]
    print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)


if __name__ == '__main__':
    main(json.loads(base64.urlsafe_b64decode(sys.argv[1])))
