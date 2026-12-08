"""Read the new runtime's receipts, JIT errors and active state only."""
import ast,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
tree=ast.parse((HERE/'read_sparse_wave_prepare.py').read_text())
code=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CODE' for t in n.targets))
code=code.replace('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1','/root/deepep-build-validation/ep16-wave-scalarfix-049a3b5-host81-bs128-v1')
extra='''
log=root/'direct-benchmark.log'
if log.is_file():
 lines=log.read_text(errors='replace').splitlines()
 d['benchmark_log_lines']=len(lines)
 d['benchmark_log_errors']=[s[:600] for s in lines if any(t in s for t in ['error:', 'RuntimeError:', 'ValueError:', 'AssertionError:', 'ImportError:'])][:18]
'''
code=code.replace("print(json.dumps(d,separators=(',',':')))",extra+"\nprint(json.dumps(d,separators=(',',':')))")
ast.parse(code)
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'JIT-fixed runtime saved diagnostic failed'
assert len(q.stdout.encode())<28000
print(q.stdout.strip())
