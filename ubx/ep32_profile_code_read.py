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
 symbols=subprocess.run(['readelf','-sW',str(build/'ubx_dispatch_ep32.o')],capture_output=True,text=True,timeout=15)
 assert symbols.returncode==0
 entries=[line.split() for line in symbols.stdout.splitlines() if len(line.split())>=8]
 symbol=next(row for row in entries if row[-1]=='ubx_dispatch_profile')
 start=int(symbol[1],16);size=int(symbol[2])
 end=start+size if size else min(int(row[1],16) for row in entries if row[3]=='FUNC' and int(row[1],16)>start)
 p=subprocess.run([str(tool),'-d',str(build/'ubx_dispatch_ep32.o')],capture_output=True,text=True,timeout=40)
 assert p.returncode==0
 body=[]
 for line in p.stdout.splitlines():
  match=re.match(r'\s*([0-9a-f]+):',line)
  if match and start<=int(match.group(1),16)<end:body.append(line)
 assert body, 'Profile entry has no disassembled instructions'
 (root/'profile-disassembly.txt').write_text('\n'.join(body))
 clocks=[line.strip() for line in body if re.search(r'CNT|CYCLE|TIMER|TIME|SYST',line,re.I)]
 if not clocks:clocks=[line.strip() for line in body if re.search(r'SPR',line,re.I)]
 result[label]={'instructions':len(body),'clock_sites':len(clocks),'clock_lines':clocks[:3]}
print(json.dumps(result))
'''
shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
shell += "python3 - <<'PY'\n"+remote+'\nPY\n'
p = subprocess.run(['ssh',*ssh_options(),'root@90.90.93.86','bash','-s'],
                   input=shell.encode(),capture_output=True,timeout=120)
pathlib.Path('ep32-profile-code-read.log').write_bytes(p.stdout+p.stderr)
assert p.returncode == 0, 'Read saved disassembly error; no kernel launched'
result = json.loads(p.stdout)
for row in result.values():
    row['clock_lines'] = [line[-70:] for line in row['clock_lines'][:2]]
output=json.dumps(result,separators=(',',':'))
assert len(output.encode()) <= 500
print(output)
