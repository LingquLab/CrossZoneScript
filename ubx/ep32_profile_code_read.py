"""Disassemble existing performance kernels only; never build or launch."""
import json
import pathlib
import subprocess
from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
remote = r'''
import json,pathlib,re,subprocess
result={}
for label,revision in [('old','b776d5d27f4f'),('new','bb2b603dcb45')]:
 root=pathlib.Path('/root/deepep-rdma-'+revision);build=root/'build/experiments/ubx_dispatch'
 cache=(root/'build/CMakeCache.txt').read_text()
 compiler=next(line.split('=',1)[1] for line in cache.splitlines() if line.startswith('BISHENG:FILEPATH='))
 tool=pathlib.Path(compiler).parent/'llvm-objdump'
 p=subprocess.run([str(tool),'-d',str(build/'ubx_dispatch_ep32.o')],capture_output=True,text=True,timeout=40)
 assert p.returncode==0
 lines=p.stdout.splitlines();start=next(i for i,line in enumerate(lines) if '<ubx_dispatch_profile>:' in line)
 end=next((i for i in range(start+1,len(lines)) if re.search(r'^[0-9a-f]+ <[^>]+>:',lines[i])),len(lines))
 body=lines[start:end]
 (root/'profile-disassembly.txt').write_text('\n'.join(body))
 clocks=[line.strip() for line in body if re.search(r'CNT|CYCLE|TIMER|TIME|SPR|SYST',line,re.I)]
 result[label]={'instructions':len(body),'clock_sites':len(clocks),'clock_lines':clocks[:3]}
print(json.dumps(result))
'''
p = subprocess.run(['ssh',*ssh_options(),'root@90.90.93.86','python3','-'],
                   input=remote.encode(),capture_output=True,timeout=100)
pathlib.Path('ep32-profile-code-read.log').write_bytes(p.stdout+p.stderr)
assert p.returncode == 0, 'Read saved disassembly error; no kernel launched'
result = json.loads(p.stdout)
for row in result.values():
    row['clock_lines'] = [line[-70:] for line in row['clock_lines'][:2]]
output=json.dumps(result,separators=(',',':'))
assert len(output.encode()) <= 500
print(output)
