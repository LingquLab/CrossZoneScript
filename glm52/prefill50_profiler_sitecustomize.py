"""Task-local analyzer hook; installed packages and collected data stay untouched."""
import hashlib
import importlib.abc
import importlib.machinery
import json
import os
from pathlib import Path
import sys
import time

from prefill50_frequency_lookup import indexed_frequency

SOURCE = Path('/usr/local/Ascend/cann-9.2.2/tools/profiler/profiler_tool/analysis/mscalculate/aic/pmu_calculator.py')
SOURCE_SHA = '22f9f02c7d86a09a9f669248e090097fa849f8d41f444d15a3155eb453834be1'
RECEIPTS = Path(__file__).resolve().parent / 'receipts'


def patch(module):
    assert Path(module.__file__).resolve() == SOURCE.resolve(), 'Unexpected analyzer module path'
    assert hashlib.sha256(SOURCE.read_text().encode()).hexdigest() == SOURCE_SHA, 'Unexpected analyzer source'
    cls = module.PmuCalculator
    original = cls._get_current_freq
    if getattr(original, '_glm52_indexed_frequency', False):
        return

    def get_current_freq(self, task_time):
        return indexed_frequency(self, task_time, original)

    get_current_freq.__name__ = original.__name__
    get_current_freq.__qualname__ = original.__qualname__
    get_current_freq._glm52_indexed_frequency = True
    cls._get_current_freq = get_current_freq
    RECEIPTS.mkdir(exist_ok=True, mode=0o700)
    record = {'pid': os.getpid(), 'parent_pid': os.getppid(), 'observed_unix': time.time(), 'source_text_sha256': SOURCE_SHA, 'module': module.__name__, 'method': 'PmuCalculator._get_current_freq', 'kernel_launch': False}
    (RECEIPTS / ('hook-' + str(os.getpid()) + '.json')).write_text(json.dumps(record))


class Loader(importlib.abc.Loader):
    def __init__(self, wrapped):
        self.wrapped = wrapped

    def create_module(self, spec):
        create = getattr(self.wrapped, 'create_module', None)
        return create(spec) if create else None

    def exec_module(self, module):
        self.wrapped.exec_module(module)
        patch(module)


class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.endswith('mscalculate.aic.pmu_calculator'):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        assert spec is not None and spec.loader is not None
        assert Path(spec.origin).resolve() == SOURCE.resolve()
        spec.loader = Loader(spec.loader)
        return spec


if __name__ == 'sitecustomize':
    sys.meta_path.insert(0, Finder())
