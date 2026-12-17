"""Identify only this task's offline compiler processes and saved execution output."""
import json,shlex
from pathlib import Path
from control_common import Control,ROOT,RUNC

def main():
 control=Control()
 code=r'''
import json,os
from pathlib import Path
r=Path(ROOT_PATH);build=r/'build/dispatch-mte-combine';source=str(build/'kernel.asc');owned=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:a=[x.decode(errors='replace') for x in (p/'cmdline').read_bytes().split(bytes([0])) if x]
 except OSError:continue
 if a and any(x==source or x.startswith(str(build)+'/kernel.') for x in a):owned.append(dict(pid=int(p.name),executable=Path(a[0]).name))
print(json.dumps(dict(owned_compiler_processes=owned,files=[dict(name=p.name,bytes=p.stat().st_size) for p in sorted(build.glob('*')) if p.is_file()])))
'''.replace('ROOT_PATH',repr(ROOT))
 row=control.call('ep64-63',RUNC+shlex.quote(code),label='offline-compiler-lifecycle',timeout=60)
 execution=Path.cwd()/'runs/gpc-mtebuild1/1/execution';out=execution/'stdout.log';text=out.read_text(errors='replace') if out.is_file() else ''
 print(json.dumps(dict(scope='Exact task compiler liveness and saved offline execution only; no compile or NPU work',query=row,saved_bridge_stdout=text[:1800],saved_execution=json.loads((execution/'execution.json').read_text()))))

if __name__=='__main__':main()
