"""Guarded compiler-only substitution; current native/runtime libraries retained."""
import json
import pathlib
import runpy
import sys

HERE = pathlib.Path(__file__).resolve().parent
PATCH = r'''
import shutil
key='dispatch.ad455cfe80d6139194ecf65ceffd1e84'
cached=pathlib.Path('/root/deepep-test-validation/ubxmatrix-dcd-f1901cc60920/jit-cache/cache')/key
target=r/'jit-cache/cache'/key
shutil.copytree(cached,target)
if RANK==0:
    binary=cached.parent.parent.parent/'compiler-ab-t101-93-v2/t101/kernel.o'
else:
    binary=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/latest-a83011cb7e8a/jit-cache-dcd2752567d0-gid1/cache/dispatch.fbfe7d50f054658bc4265ffb6d96f988/kernel.o')
expected='db64711f08e06532b32ac5e8cc9ddbbc48e8c420e8bcf4ab49c3ded2dda1fea2'
assert hashlib.sha256(binary.read_bytes()).hexdigest()==expected
shutil.copyfile(binary,target/'kernel.o')
(r/'compiler-substitution.json').write_text(json.dumps({'diagnostic_only':True,'kernel_sha256':expected,'runtime':'unchanged CANN93 native and SHMEM','cache_key':key,'original_metadata_retained':True}))
'''

def main():
    sys.path.insert(0, str(HERE))
    import run_roce433_pair as template
    template.PREP += PATCH
    source = (HERE / 'run_ubx_matrix.py').read_text()
    source = source.replace('for label,rev in specs.SPECS:', 'for label,rev in specs.SPECS[:1]:')
    source = source.replace('ubx-matrix-run', 'dcd-t101-kernel-run')
    source = source.replace("root='/root/deepep-test-validation/ubxmatrix-'", "root='/root/deepep-test-validation/dcd-t101-kernel-'")
    ns = {'__name__': 'compiler_substitution', '__file__': str(HERE / 'run_ubx_matrix.py')}
    exec(compile(source, 'compiler-substitution.py', 'exec'), ns)
    ns['main']()
    base = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b')
    result = json.loads((base / 'dcd-t101-kernel-run-status.json').read_text())
    root = result['results'][0]['root']
    shared = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    m = runpy.run_path(str(shared / 'productfa10-performance-driver.py'))
    code = "import pathlib,json,hashlib; r=pathlib.Path(ROOT); print(json.dumps({'diagnostic_only':True,'actual_kernels':[{'cache':p.parent.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in (r/'jit-cache/cache').glob('*/kernel.o')]}))"
    rows = [{'host': h, 'evidence': m['remote'](h, 'ROOT='+repr(root)+'\n'+code, 45)} for h in ['90.90.93.81', '90.90.93.86']]
    print(json.dumps({'diagnostic_only': True, 'provenance': rows}))

if __name__ == '__main__':
    main()
