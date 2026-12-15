"""Run the unmodified test entry and hold each spawned child just before test()."""
import sys
from pathlib import Path
import multiprocessing.spawn as _spawn
_boot_dir = Path(__file__).resolve().parent
_original = Path.cwd() / 'tests/test_mega_moe.py'
sys.path.insert(0, str(_original.parent))
# Keep the real launcher filename in __main__ so multiprocessing reloads this
# wrapper on spawn. Pass the test's own path for its adjacent defaults file.
if __name__ == '__main__':
    _get_prep = _spawn.get_preparation_data
    def _prep(name):
        data = _get_prep(name)
        data['init_main_from_path'] = str(_boot_dir / 'preload.py')
        return data
    _spawn.get_preparation_data = _prep
__file__ = str(_original)
exec(compile(_original.read_bytes(), str(_original), 'exec'), globals())
if __name__ == '__mp_main__':
    import os,time
    if torch.npu.is_initialized():
        raise RuntimeError('Unexpected device initialization during CPU preload')
    (_boot_dir / ('cpu-ready-' + str(os.getpid()))).touch()
    _limit=time.monotonic()+1050
    while not (_boot_dir/'go').exists():
        if (_boot_dir/'stop').exists() or time.monotonic()>_limit:
            raise SystemExit(1)
        time.sleep(.05)
