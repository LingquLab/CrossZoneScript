"""为本次测试建立独立 SDK 路径，引用原安装，不修改共享 SDK。"""
import hashlib
import json
from pathlib import Path


def create_hybrid_toolkit(target, compiler, runtime):
    target, compiler, runtime = map(Path, (target, compiler, runtime))
    assert target.parent == Path('/home/c00996840/ai/exp/.exp-validation')
    assert target.name == 'toolkit-cann93-compiler-cann92-runtime'
    assert target.parent.is_dir() and not target.parent.is_symlink()
    assert not target.exists() and not target.is_symlink(), 'existing_hybrid_toolkit_requires_inspection'
    assert compiler == Path('/mnt/share/chenxu/cann-9.3.0')
    assert runtime == Path('/home/Ascend/cann-9.2.0')
    config_relative = Path('opp/built-in/op_impl/aicpu/config/libscatter_aicpu_kernel.json')
    assert (runtime / config_relative).is_file(), 'runtime_scatter_aicpu_config_missing'
    assert (compiler / 'bin/bisheng').is_file() and (runtime / 'lib64/libhcomm.so').is_file()
    target.mkdir()
    links = {}
    def link(path, source):
        assert not path.exists() and not path.is_symlink()
        source = source.resolve(strict=True)
        path.symlink_to(source, target_is_directory=source.is_dir())
        links[path.relative_to(target).as_posix()] = str(source)
    for source in compiler.iterdir():
        if source.name.startswith('.') or source.name in ('aarch64-linux', 'lib64', 'opp'):
            continue
        link(target / source.name, source)
    link(target / 'lib64', runtime / 'lib64')
    link(target / 'opp', runtime / 'opp')
    arch = target / 'aarch64-linux'
    arch.mkdir()
    for source in (compiler / 'aarch64-linux').iterdir():
        if source.name.startswith('.'):
            continue
        selected = runtime / 'aarch64-linux/lib64' if source.name == 'lib64' else source
        if source.name == 'opp':
            selected = runtime / 'opp'
        link(arch / source.name, selected)
    assert (target / 'bin/bisheng').resolve() == (compiler / 'bin/bisheng').resolve()
    assert (target / config_relative).resolve() == (runtime / config_relative).resolve()
    assert (target / 'lib64/libhcomm.so').resolve() == (runtime / 'lib64/libhcomm.so').resolve()
    result = dict(toolkit_home=str(target), compiler_root=str(compiler), runtime_root=str(runtime),
        compiler_sha256=hashlib.sha256((target / 'bin/bisheng').read_bytes()).hexdigest(),
        hcomm_sha256=hashlib.sha256((target / 'lib64/libhcomm.so').read_bytes()).hexdigest(),
        scatter_aicpu_config=str((target / config_relative).resolve()), links=links)
    (target / 'validation-manifest.json').write_text(json.dumps(result, indent=2))
    return {k:v for k,v in result.items() if k != 'links'}
