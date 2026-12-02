"""Measure TileXR UBX empty entry with the proven LL script clock/profiler path."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent
TILEXR_PATCH=r'''
source=launcher.read_text()
source=source.replace('Path(__file__).with_name("test_dispatch.py")', 'Path('+repr(str(launcher.with_name('test_dispatch.py')))+')')
source=source.replace('PROJECT_ROOT = Path(__file__).resolve().parents[2]', 'PROJECT_ROOT = Path('+repr(str(launcher.resolve().parents[2]))+')')
old='DISPATCH_PROFILER_ENTRIES = ("dispatch_server_dedup_kernel", "dispatch_jit")'
assert old in source
source=source.replace(old,'DISPATCH_PROFILER_ENTRIES = ("tilexr_ep_ubx_kernel",)')
a=source.index('    def dispatch():',source.index('def run_case('));b=source.index('    import hashlib',a)
original=source[a:b].replace('    def dispatch():','    def _prepare_dispatch_output():',1)
replacement=original+"""    # One setup-only empty DeepEP call supplies API return objects, outside profiling.
    _tx_cached = _prepare_dispatch_output()
    import ctypes
    from deep_ep._runtime import runtime_of
    _tx_runtime = runtime_of(buffer)
    _tx_bridge = ctypes.CDLL('/root/deepep-validation-6473-newpair-v1/tilexr-empty81-v1/launch.so')
    _tx_bridge.tilexr_empty_init.argtypes = [ctypes.c_char_p]
    _tx_bridge.tilexr_empty_init.restype = ctypes.c_int
    _tx_bridge.tilexr_empty_launch.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _tx_bridge.tilexr_empty_launch.restype = ctypes.c_int
    _tx_rc = _tx_bridge.tilexr_empty_init(b'/root/deepep-validation-6473-newpair-v1/tilexr-empty81-v1/kernel.o')
    if _tx_rc: raise RuntimeError('TileXR empty binary load status=' + str(_tx_rc))
    def dispatch():
        rc = _tx_bridge.tilexr_empty_launch(ctypes.c_void_p(_tx_runtime.stream.npu_stream), rank)
        if rc: raise RuntimeError('TileXR empty kernel launch status=' + str(rc))
        return _tx_cached

"""
source=source[:a]+replacement+source[b:]
copy=r/'test_ep_low_latency_tilexr_empty.py';copy.write_text(source)
launch=r/'launch.sh';text=launch.read_text();assert str(launcher) in text;text=text.replace(str(launcher),str(copy));launch.write_text(text)
(r/'tilexr-empty-contract.json').write_text(json.dumps({'entry':'tilexr_ep_ubx_kernel','parameter_bytes':328,'cores':56,'clock_align':True,'measurement':'profiler_kernel_duration','harness':'test_ep_low_latency.py private adapter','setup_only_deepep_call':True,'dispatch_correctness':'intentionally_skipped'}))
'''
def main():
 sys.path.insert(0,str(HERE))
 import run_empty_dispatch81_ep16 as base
 base.EMPTY_PATCH+=TILEXR_PATCH
 base.main()
if __name__=='__main__':main()
