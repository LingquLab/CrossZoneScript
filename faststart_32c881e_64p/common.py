"""Pinned v2 fast-start candidate; established 64P preparation and guarded runtime."""
import ast
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / 'm128_bs256_repeat_20261215'))
_spec = importlib.util.spec_from_file_location('repeat_common_v2', REPO / 'm128_bs256_repeat_20261215/common.py')
repeat_common = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(repeat_common)
sys.path.insert(0, str(HERE))

ROOT = '/dev/shm/pr43-faststart-32c881e-profile64-20261215-948612e9'
WORK = Path('D:/7_server_check/crose-zone/faststart-32c881e-profile64-20261215-948612e9')
COMMITS = {'m128': '409f609c672d16b368ea97001daa91b7e8c94012',
           'faststart': '32c881ea66475aa4f918d98b4c932890a35ea8ba'}
CANN = '/usr/local/Ascend/cann-9.3.0.P257'
BASELINE = '/home/hzy/test-runs/pr43-faststart-a627e73-profile64-20261214/m128'
FAST_CONFIG = dict(first_packet_backend='MTE', mte_tokens_per_peer=6,
                   ordered_route_scan=True, ownership='static', continuation_backend='URMA')
HOSTS, GROUPS = repeat_common.HOSTS, repeat_common.GROUPS
PORTS, CONTAINERS = repeat_common.PORTS, repeat_common.CONTAINERS
jump = repeat_common.jump


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def runtime_files():
    repeat_common.ROOT = ROOT
    repeat_common.ARTIFACT_ROOT = ROOT
    files = repeat_common.bundle()
    files['constants.py'] = ('COMMITS=' + repr(COMMITS) + '\nROOT=' + repr(ROOT)
        + '\nCANN=' + repr(CANN) + '\nHOSTS=' + repr(HOSTS)
        + '\nPORTS=' + repr(PORTS) + '\nCONTAINERS=' + repr(CONTAINERS)
        + '\nGROUPS=' + repr(GROUPS) + '\nRESOURCE_WAIT_SECONDS=300\n'
        + 'COMPILER_OVERRIDE="+-U__cpp_concepts"\n'
        + 'ARTIFACTS={branch:ROOT+"/"+branch for branch in COMMITS}\n')
    old = 'dict(pre_packets=8,send_cores=32,experts=1,chunks=1)'
    for name in ['worker.py', 'controller.py']:
        assert old in files[name]
        files[name] = files[name].replace(old, repr(FAST_CONFIG))
    files['worker.py'] = files['worker.py'].replace("'urma-fast-start-write'", "'mte-first-wave-urma-continuation'")
    files['native_profile.py'] = files['native_profile.py'].replace(
        'First-packet native span includes packing/waits/drain/request issue; it is not remote completion.',
        'First-packet v2 native span measures MTE prefix copy through ready publication; later URMA WQE issue is a separate continuation.')
    files.pop('repeat_server.py')
    files['campaign_server.py'] = (HERE / 'campaign_server.py').read_text()
    for name, code in files.items():
        ast.parse(code, filename=name)
    return files


def build_files():
    config = sys.modules['config']
    config.ROOT, config.COMMITS = ROOT, COMMITS
    config.CANN, config.HOSTS, config.BASELINE_ARTIFACTS = CANN, HOSTS, BASELINE
    mod = load('v2_offline_bundle', REPO / 'podc_faststart_profile64/bundle.py')
    files = mod.files()
    files['constants.py'] = ('COMMITS=' + repr(COMMITS) + '\nROOT=' + repr(ROOT)
        + '\nCANN=' + repr(CANN) + '\nHOSTS=' + repr(HOSTS)
        + '\nBASELINE_ARTIFACTS=' + repr(BASELINE)
        + '\nARTIFACTS={branch:ROOT+"/"+branch for branch in COMMITS}\n')
    code = files['build_server.py']
    start = code.index("                for name, value in [('PRE_PACKETS', 8)")
    end = code.index("            if not list((snapshot / 'deep_gemm').glob('_C*.so')):", start)
    code = code[:start] + '''                assert re.search(r'#define DEEP_GEMM_DISPATCH_FAST_MTE_TOKENS\\s+6(?:\\s|$)', layout)
                record['default_fast_start'] = FAST_CONFIG_VALUE
''' .replace('FAST_CONFIG_VALUE', repr(FAST_CONFIG)) + code[end:]
    # Old cache metadata can retain include paths from the earlier campaign. Rebind
    # only metadata paths and require identical keys before archiving reusable ELFs.
    before = "            archive_path = ROOT / (branch + '-prepared.tar.gz')"
    after = '''            import cache_tools
            for entry in ready['entries']:
                folder = task / 'jit/cache' / entry['entry']
                meta_path = folder / 'meta.json'
                meta = json.loads(meta_path.read_text())
                meta['config']['include_dirs'] = [str(snapshot / 'deep_gemm/include')]
                meta['config']['python_library_root'] = str(snapshot / 'deep_gemm')
                assert cache_tools.cache_key((folder / 'kernel.asc').read_bytes().decode(), meta) == entry['entry'].split('.', 1)[1]
                meta_path.write_text(json.dumps(meta, indent=2))
''' + before
    assert code.count(before) == 1
    files['build_server.py'] = code.replace(before, after)
    for name, code in files.items():
        ast.parse(code, filename=name)
    return files


def encode(files):
    return {n: dict(data=base64.b64encode(c.encode()).decode(),
                   sha256=hashlib.sha256(c.encode()).hexdigest()) for n, c in files.items()}


def save(name, data):
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / name).write_text(json.dumps(data, indent=2), encoding='utf-8')
