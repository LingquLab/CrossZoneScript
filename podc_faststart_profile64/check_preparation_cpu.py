"""Audit offline phase, generated workspace probe, variant coverage and bindings."""
import ast
from pathlib import Path
import tempfile
import types
from unittest.mock import patch

import bundle
import config


def main():
    files = bundle.files()
    for name, code in files.items():
        ast.parse(code, filename=name)
    tree = ast.parse(files['offline_cache.py'])
    source_expression = next(node.value for node in ast.walk(tree) if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr == 'write_text' and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == 'cpp')
    loop = next(node for node in ast.walk(tree) if isinstance(node, ast.For)
        and isinstance(node.target, ast.Tuple) and [getattr(n, 'id', None) for n in node.target.elts] == ['urma', 'timer'])
    for branch in ['m128', 'faststart']:
        cpp = eval(compile(ast.Expression(source_expression.args[0]), '<workspace>', 'eval'),
                   dict(geometry=True, task=Path('/task') / branch))
        assert '256u,512u,1024u' in cpp
        assert ('for(bool dispatch:{false})' if branch == 'm128' else 'for(bool dispatch:{true,false})') in cpp
        assert 'GEOMETRY_K' not in cpp and 'DISPATCH_VALUES' not in cpp
        variants = set()
        for bs in [256, 512, 1024]:
            for dispatch in ([False] if branch == 'm128' else [False, True]):
                values = eval(compile(ast.Expression(loop.iter), '<variants>', 'eval'), dict(task=Path('/task') / branch, dispatch=dispatch))
                variants.update((bs, dispatch, urma, timer) for urma, timer in values)
        expected = {(bs, False, True, False) for bs in [256, 512, 1024]} | {(bs, False, False, False) for bs in [256, 512, 1024]}
        if branch == 'faststart':
            expected = {(bs, True, True, timer) for bs in [256, 512, 1024] for timer in [False, True]} | {(bs, False, False, False) for bs in [256, 512, 1024]}
        assert variants == expected
    module = types.ModuleType('generated_constants')
    exec(files['constants.py'], module.__dict__)
    assert module.COMMITS == config.COMMITS
    assert module.ARTIFACTS == {branch: config.ROOT + '/' + branch for branch in config.COMMITS}
    builder = types.ModuleType('generated_builder')
    # Load only the manifest check; other functions need the protected build environment.
    parsed = ast.parse(files['build_server.py'])
    function = next(node for node in parsed.body if isinstance(node, ast.FunctionDef) and node.name == 'require_manifest')
    builder.COMMITS = config.COMMITS
    exec(compile(ast.Module(body=[function], type_ignores=[]), '<manifest-check>', 'exec'), builder.__dict__)
    builder.require_manifest(dict(commit=config.COMMITS['m128'], files={}), 'm128')
    builder.require_manifest(dict(commit=config.COMMITS['faststart'], source_modified=False, source_patch=None), 'faststart')
    for invalid in [dict(commit='wrong'), dict(commit=config.COMMITS['m128'], source_modified=True), dict(commit=config.COMMITS['m128'], source_patch='patch')]:
        try:
            builder.require_manifest(invalid, 'm128')
        except AssertionError:
            pass
        else:
            raise AssertionError('Invalid source manifest accepted')
    # Storage rejection must precede transfers in the actual generated deployment helper.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'prepare_bastion.py'
        path.write_text(files['prepare_bastion.py'])
        prepared = types.ModuleType('generated_prepare')
        prepared.__file__ = str(path)
        with patch.dict(__import__('sys').modules, constants=module):
            exec(compile(files['prepare_bastion.py'], str(path), 'exec'), prepared.__dict__)
        calls = []
        def reject(argv, timeout):
            calls.append(argv)
            raise AssertionError('Insufficient original storage')
        with patch.object(prepared, 'command', side_effect=reject):
            try:
                prepared.sync('host', [])
            except AssertionError:
                pass
            else:
                raise AssertionError('Storage failure must stop deployment')
        assert len(calls) == 1 and calls[0][0] == 'ssh'
    assert 'occupancy()' not in files['build_server.py']
    assert 'torch.npu.set_device' not in files['build_server.py']
    print('PASS: offline-only deployment; 8 baseline and 11 fast-start variants; exact commits; low-space guard')


if __name__ == '__main__':
    main()
