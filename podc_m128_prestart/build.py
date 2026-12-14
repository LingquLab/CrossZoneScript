"""Keep m128 computation unchanged; change only the startup gate and deadlines."""
import ast
from pathlib import Path

ROOT = '/home/hzy/test-runs/pr43-m128-409f609-64p-prestart-20261214'
OLD_ROOT = '/home/hzy/test-runs/pr43-m128-409f609-64p-retry-20261213'
COMMIT = '409f609c672d16b368ea97001daa91b7e8c94012'
PREVIOUS_RUN = '20261214T051801Z-m128-bs256-environment-smoke'


def replace_once(source, before, after):
    assert source.count(before) == 1, before
    return source.replace(before, after, 1)


def files():
    here = Path(__file__).parent
    original = here.parent / 'podc_m128_retry'
    names = ['worker.py', 'launch.py', 'controller.py', 'occupancy.py',
             'ownership_guard.py', 'measurement_finished.py', 'verify_server.py',
             'cache_tools.py', 'profile_analysis.py']
    bundle = {name: (original / name).read_text() for name in names}
    bundle['worker.py'] = replace_once(
        bundle['worker.py'], "if __name__=='__main__':raise SystemExit(main())",
        "if __name__=='__main__':\n from gate import wait\n wait(torch.npu,ROOT,args.run_id)\n raise SystemExit(main())",
    )
    bundle['launch.py'] = replace_once(
        bundle['launch.py'], 'if time.monotonic()-began>=600:stop();code=124;break',
        "start=output/('node'+node+'-start.json')\n   if start.is_file() and not released:began=time.monotonic();released=True\n   if time.monotonic()-began>=(600 if released else 2600):stop();code=124;break",
    )
    bundle['launch.py'] = replace_once(bundle['launch.py'], '  began=time.monotonic()\n', '  began=time.monotonic();released=False\n')
    for name in ['gate.py', 'lease.py', 'run_server.py']:
        bundle[name] = (here / name).read_text()
    for source in bundle.values():
        ast.parse(source)
    return bundle
