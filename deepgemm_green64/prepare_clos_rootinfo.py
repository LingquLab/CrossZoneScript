"""在57的共享任务目录生成并用固定SDK校验本机的Clos URMA路由配置。"""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

WORK = Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work')
PARSER_BLOBS = {
    'tilexr_hccp_defs.h': '8f0f38705f5384a0130b66e0f2f70994a33b8609',
    'tilexr_udma_root_info.cpp': 'a2a03e78119bc3b17fadafc11cb8e9a777df2f23',
    'tilexr_udma_root_info.h': '5a1d0300b7ad72b2a993174382f73ac99258bae6',
}
PROBE = r'''
#include "udma/tilexr_udma_root_info.h"
#include <iostream>
int main(int argc, char **argv) {
    TileXR::UDMARootInfo info;
    std::string error;
    if (argc != 2 || !TileXR::LoadUDMARootInfoFromPath(argv[1], info, &error)) {
        std::cerr << error;
        return 1;
    }
    if (info.deviceToLocalId.size() != 8) return 2;
    for (uint32_t i = 0; i != 8; ++i) {
        uint32_t local, index;
        if (!TileXR::ResolveUDMALocalId(info, i, local) ||
            !TileXR::ResolveUDMAPortCountEid(info, local, 6, index)) return 3;
        std::cout << i << " " << local << " " << index << "\n";
    }
}
'''


def filter_ipv4(obj):
    count = 0
    if isinstance(obj, list):
        kept = []
        for entry in obj:
            if isinstance(entry, dict) and 'addr' in entry and any(
                    isinstance(v, str) and v.upper() == 'IPV4' for v in entry.values()):
                ipaddress.IPv4Address(entry['addr'])
                count += 1
            else:
                count += filter_ipv4(entry)
                kept.append(entry)
        obj[:] = kept
    elif isinstance(obj, dict):
        count += sum(filter_ipv4(value) for value in obj.values())
    return count


def prepare():
    comm = WORK / 'TileXR/source/src/comm'
    for name, expected in PARSER_BLOBS.items():
        content = (comm / 'udma' / name).read_bytes()
        blob = b'blob ' + str(len(content)).encode() + b'\0' + content
        if hashlib.sha1(blob).hexdigest() != expected:
            raise RuntimeError(f'SDK 365cb557 parser source differs: {name}')
    directory = WORK / 'rootinfo/node57'
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        stage = Path(tmp)
        raw = stage / 'raw.json'
        def run(args, **kwargs):
            return subprocess.run(args, capture_output=True, timeout=90, check=True,
                                  env=dict(os.environ, TMPDIR=tmp), **kwargs)
        run(['/usr/local/bin/mindcluster-tools', 'rootinfo', '--output', str(raw)])
        doc = json.loads(raw.read_bytes())
        count = filter_ipv4(doc)
        clean = stage / 'clos.json'
        clean.write_text(json.dumps(doc, ensure_ascii=False) + '\n', encoding='utf-8')
        exe = stage / 'verify-rootinfo'
        run(['/usr/bin/g++', '-std=c++17', '-I', str(comm),
             str(comm/'udma/tilexr_udma_root_info.cpp'), '-x', 'c++', '-',
             '-o', str(exe)], input=PROBE.encode())
        checked = run([str(exe), str(clean)]).stdout.decode().splitlines()
        rows = [list(map(int, line.split())) for line in checked]
        assert [r[0] for r in rows] == list(range(8))
        digest = hashlib.sha256(clean.read_bytes()).hexdigest()
        raw.replace(directory/'raw.json')
        clean.replace(directory/'clos.json')
    return dict(host='7.248.102.57', rootinfo=str(directory/'clos.json'),
                sha256=digest, filtered_ipv4=count, devices_with_six_port_eid=len(rows),
                uburma_nodes=sum(p.is_char_device() for p in Path('/dev/uburma').glob('*')),
                ummu_tid=Path('/dev/ummu/tid').is_char_device(), npu_workloads_started=False)


if __name__ == '__main__':
    if sys.argv[1:] == ['--on-leader']:
        try:
            result = prepare()
        except subprocess.CalledProcessError as error:
            detail = error.stderr.decode(errors='replace')[-700:]
            print(json.dumps(dict(error=f'{Path(error.cmd[0]).name} rc={error.returncode} {detail}')))
            sys.exit(1)
        assert result['uburma_nodes'] and result['ummu_tid']
    else:
        from session_ssh import SessionSSH
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--args-file', required=True)
        args = parser.parse_args()
        with SessionSSH(Path(args.args_file).parent/'ssh-logs') as ssh:
            result = ssh.run('7.248.102.57', Path(__file__).read_text(encoding='utf-8'),
                             'clos-rootinfo', timeout=330, args=['--on-leader'])
    print(json.dumps(result))
