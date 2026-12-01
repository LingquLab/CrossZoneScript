"""Construct and check all 64 rank images against the candidate ABI in blue."""
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

tilexr, probe, prefill = map(Path, sys.argv[1:])
here = Path(__file__).resolve().parent
pipeline = json.loads(subprocess.check_output([probe, 'pipeline']))
sys.path.insert(0, str(tilexr / 'tools/unitest/simulator/experiments/inter_server_send/sst'))
import loader

def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

fixture = load_module('current_fixture', here / 'fixture.py')
runtime = load_module('runtime', here.parent / 'ht_tunable_workspace/runtime.py')
env = os.environ | {'TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST': '0'}
with tempfile.TemporaryDirectory(prefix='ht-multi-jetty-plans-') as directory:
    temp = Path(directory)
    with zipfile.ZipFile(here/'plans.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
        for rank in range(64):
            abi = json.loads(subprocess.check_output([probe, str(rank), '4', '128', '8',
                                                      '8', '8', '2026', '-', '64', '8']))
            assert abi['abi_size'] == 280 and len(abi['fields']) == 54
            abi['pipeline_fields'] = pipeline['fields']
            abi['pipeline_size'] = pipeline['abi_size']
            images = runtime.runtime_images(abi, rank, 2**20)
            mem = fixture.shared_fixture.fullmesh(abi, rank, runtime, images)['fullmesh_mem']
            (temp/'mem').write_bytes(mem)
            subprocess.run([prefill, str(rank), temp/'mem', temp/'plan', '4'], check=True, env=env)
            args, wqes, schedule = [(temp/('plan.' + ext)).read_bytes()
                                    for ext in ('args', 'bin', 'schedule')]
            binding, golden, _ = fixture.build_rank(rank, abi, args, wqes, (None, runtime), schedule)
            assert golden.keys() == binding['exports'].keys() == set(fixture.NAMES)
            packed, _ = loader.pack_arguments(binding['fields'], binding['abi_size'])
            assert len(packed) == len(args)
            for peer in range(8):
                if peer == rank % 8:
                    continue
                for chunk in range(4):
                    _, count, _, requested, _ = struct.unpack_from('<3Q2I', wqes, 512 + (peer*4+chunk)*32)
                    assert (count, requested) == (1, 1)
            for name, data in [('abi.json', json.dumps(abi).encode()), ('args', args),
                               ('prefill', wqes), ('schedule', schedule)]:
                archive.writestr(f'{rank}/{name}', data)
print('Verified 64 parameter blocks, WQE directories, and golden regions')
