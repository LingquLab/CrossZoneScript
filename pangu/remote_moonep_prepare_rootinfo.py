"""Create an EID-only private RootInfo and validate it with the pinned native parser on CPU."""
import hashlib
import json
import pathlib
import re
import subprocess
import sys

alias = sys.argv[1]
assert alias in ('ma-0', 'ma-1', 'ma-2')
commit = '24db130f6d8e22595d6a71eb0455e1943e793be0'
base = pathlib.Path.home() / 'work/tilexr_moonep_validation'
source = base / 'ma-2' / commit / 'TileXR'
assert json.loads((source.parent / 'source.json').read_text())['commit'] == commit
directory = base / alias / commit / 'rootinfo-config-v1'
directory.mkdir(parents=True, exist_ok=True)
original_path = pathlib.Path('/etc/hccl_rootinfo.json')
original_bytes = original_path.read_bytes()
original = json.loads(original_bytes)
removed = []
omitted = object()


def filter_addresses(value):
    if isinstance(value, dict):
        if 'addr' in value:
            if value.get('addr_type') != 'EID':
                assert value.get('addr_type') == 'IPV4', 'Unexpected address type'
                removed.append(value['addr_type'])
                return omitted
            assert re.fullmatch('[0-9a-fA-F]{32}', value['addr'])
            assert isinstance(value['ports'], list) and all(isinstance(p, str) for p in value['ports'])
        result = {}
        for key, child in value.items():
            filtered = filter_addresses(child)
            if filtered is not omitted:
                result[key] = filtered
        return result
    if isinstance(value, list):
        result = []
        for child in value:
            filtered = filter_addresses(child)
            if filtered is not omitted:
                result.append(filtered)
        return result
    return value


normalized = filter_addresses(original)
assert len(removed) == 8
assert normalized['topo_file_path'] == original['topo_file_path']
assert normalized['rank_count'] == 8
assert [(x['device_id'], x['local_id']) for x in normalized['rank_list']] == [
    (x['device_id'], x['local_id']) for x in original['rank_list']]
config = directory / 'rootinfo-eid-only.json'
encoded = json.dumps(normalized, indent=2) + '\n'
if config.exists():
    assert config.read_text() == encoded, 'Existing private configuration differs'
else:
    config.write_text(encoded)
config.chmod(0o600)

helper_source = r'''
#include "udma/tilexr_udma_root_info.h"
#include <iostream>
int main(int argc, char** argv) {
    if (argc != 2) return 2;
    TileXR::UDMARootInfo root;
    std::string error;
    if (!TileXR::LoadUDMARootInfoFromPath(argv[1], root, &error)) {
        std::cout << "parse_failed: " << error << '\n';
        return 3;
    }
    std::vector<TileXR::UDMATopologyEdge> edges;
    if (!TileXR::LoadUDMATopologyFromPath(root.topoPath, edges, &error)) {
        std::cout << "topology_failed: " << error << '\n';
        return 4;
    }
    unsigned resolved = 0;
    for (unsigned device = 0; device != 8; ++device) {
        uint32_t local = 0, six = 0, two = 0;
        if (!TileXR::ResolveUDMALocalId(root, device, local) ||
            !TileXR::ResolveUDMAPortCountEid(root, local, 6, six) ||
            !TileXR::ResolveUDMAPortCountEid(root, local, 2, two) || six == two) return 5;
        for (unsigned peer = 0; peer != 8; ++peer) {
            if (peer == device) continue;
            uint32_t remote = 0, eid = 0;
            if (!TileXR::ResolveUDMALocalId(root, peer, remote) ||
                !TileXR::ResolveUDMATopologyEid(root, edges, local, remote, eid)) return 6;
            ++resolved;
        }
    }
    std::cout << "{\"devices\":" << root.deviceToLocalId.size()
              << ",\"eids_per_device\":" << root.eidCount
              << ",\"directed_local_routes\":" << resolved
              << ",\"port_count_6_and_2\":true}" << '\n';
}
'''
helper_cpp = directory / 'validate_rootinfo.cpp'
helper_cpp.write_text(helper_source)
helper = directory / 'validate_rootinfo'
parser = source / 'src/comm/udma/tilexr_udma_root_info.cpp'
with (directory / 'compile.log').open('wb') as stream:
    compiled = subprocess.run(['c++', '-std=c++17', '-O2', '-I', str(source / 'src/comm'),
                               str(helper_cpp), str(parser), '-o', str(helper)],
                              stdout=stream, stderr=subprocess.STDOUT, timeout=60)
assert compiled.returncode == 0, 'CPU helper compilation failed; compile.log retained'
baseline = subprocess.run([str(helper), str(original_path)], capture_output=True, text=True, timeout=10)
assert baseline.returncode == 3 and '32-digit hex addr' in baseline.stdout
validated = subprocess.run([str(helper), str(config)], capture_output=True, text=True, timeout=10)
(directory / 'validation.stdout').write_text(validated.stdout)
(directory / 'validation.stderr').write_text(validated.stderr)
assert validated.returncode == 0, 'Native parser/route validation failed; evidence retained'
native = json.loads(validated.stdout)
assert native == {'devices': 8, 'eids_per_device': 9, 'directed_local_routes': 56,
                  'port_count_6_and_2': True}
assert original_path.read_bytes() == original_bytes
result = {'status': 'PASS', 'alias': alias, 'source_commit': commit,
          'config': str(config), 'config_sha256': hashlib.sha256(config.read_bytes()).hexdigest(),
          'original_sha256': hashlib.sha256(original_bytes).hexdigest(),
          'original_unchanged': True, 'removed_ipv4_entries': len(removed),
          'baseline_native_parse': 'expected_failure', 'native_validation': native,
          'device_work_launched': False}
(directory / 'result.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
