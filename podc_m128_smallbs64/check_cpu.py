"""Check generated small-BS variants and launch/wait contracts without NPU access."""
import ast
from pathlib import Path

import bundle
import config
import runtime_bundle
import run_group


def main():
    prepared = bundle.files()
    runtime = runtime_bundle.files()
    for name, code in {**prepared, **runtime}.items():
        ast.parse(code, filename=name)
    assert list(config.COMMITS) == ['m128']
    tree = ast.parse(prepared['offline_cache.py'])
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute) and n.func.attr == 'write_text'
        and isinstance(n.func.value, ast.Name) and n.func.value.id == 'cpp')
    cpp = eval(compile(ast.Expression(call.args[0]), '<workspace>', 'eval'),
               dict(geometry=True, task=Path('/task/m128')))
    assert 'for(unsigned bs:{32u,64u,128u}) for(bool dispatch:{false})' in cpp
    assert 'DISPATCH_VALUES' not in cpp and 'GEOMETRY_K' not in cpp
    loop = next(n for n in ast.walk(tree) if isinstance(n, ast.For)
        and isinstance(n.target, ast.Tuple) and [getattr(x, 'id', '') for x in n.target.elts] == ['urma', 'timer'])
    variants = {(bs, False, urma, timer) for bs in (32, 64, 128)
        for urma, timer in eval(compile(ast.Expression(loop.iter), '<variants>', 'eval'),
                               dict(task=Path('/task/m128'), dispatch=False))}
    assert variants == {(bs, False, urma, False) for bs in (32, 64, 128) for urma in (True, False)}
    assert 'len(records) == 1' in prepared['build_server.py']
    assert 'faststart-source.tar.gz' not in prepared['prepare_bastion.py']
    assert 'choices=[32,64,128]' in runtime['worker.py']
    assert 'WAIT_SECONDS = 300' in runtime['prestart_protocol.py']
    assert "plan = [('m128', 'baseline')]" in runtime['run_server.py']
    assert 'remaining = 300 -' in runtime['run_server.py']
    assert runtime['prestart_protocol.py'].index('proc.wait(timeout=675)') < runtime['prestart_protocol.py'].index('proc.communicate(timeout=10)')
    assert "if not r['pass_']" not in runtime['run_server.py']
    for bs in (32, 64, 128):
        ast.parse(run_group.source(bs))
    print('PASS: six small-BS variants plus clock pair, m128-only plan, 300s wait, fixed lease pipe, generated syntax')


if __name__ == '__main__':
    main()
