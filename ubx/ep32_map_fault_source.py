"""Build a separate line-table ELF; map PC only if executable sections are identical."""
import json
import pathlib
import subprocess

from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
remote = r'''
import hashlib,json,pathlib,re,shlex,struct,subprocess
root=pathlib.Path('/root/deepep-rdma-3ca6e034ae01')
assert (root/'validation-owner').read_text().startswith('6280c6319e67')
build=root/'build/experiments/ubx_dispatch'
make=(build/'CMakeFiles/ubx_dispatch_kernel.dir/build.make').read_text()
def argv(line):
 tokens=shlex.split(line.strip())
 if tokens[0]=='cd':
  assert tokens[2]=='&&'
  tokens=tokens[3:]
 assert not any(token in ('&&',';','|') for token in tokens)
 return tokens
compile_command=next(argv(line) for line in make.splitlines() if '/kernel/dispatch.cpp' in line and ' -c ' in line and ' -o ' in line)
link_command=next(argv(line) for line in make.splitlines() if ' --static ' in line and 'ubx_dispatch_ep32_rel.o' in line)
rel=build/'ubx_dispatch_fault_lines_rel.o'; elf=build/'ubx_dispatch_fault_lines.o'
assert not rel.exists() and not elf.exists(), 'Saved debug build exists; do not rebuild'
old_rel=compile_command[compile_command.index('-o')+1]
compile_command[compile_command.index('-o')+1]=str(rel)
compile_command.insert(1,'-gline-tables-only')
link_command=[str(rel) if arg==old_rel else arg for arg in link_command]
link_command[link_command.index('-o')+1]=str(elf)
result={'stage':'compile'}
with (root/'fault-lines-build-02.log').open('xb') as log:
 p=subprocess.run(compile_command,cwd=build,stdout=log,stderr=subprocess.STDOUT,timeout=300)
 result['exit']=p.returncode
 if p.returncode==0:
  result['stage']='link'
  p=subprocess.run(link_command,cwd=build,stdout=log,stderr=subprocess.STDOUT,timeout=60)
  result['exit']=p.returncode
if result['exit']==0:
 def code_sections(path):
  data=path.read_bytes(); assert data[:6]==b'\x7fELF\x02\x01'
  header=struct.unpack_from('<16sHHIQQQIHHHHHH',data)
  sections=[struct.unpack_from('<IIQQQQIIQQ',data,header[6]+i*header[11]) for i in range(header[12])]
  names=sections[header[13]]; strings=data[names[4]:names[4]+names[5]]
  return [(strings[s[0]:].split(b'\0',1)[0].decode(),s[3],hashlib.sha256(data[s[4]:s[4]+s[5]]).hexdigest()) for s in sections if s[2]&4]
 original=code_sections(build/'ubx_dispatch_ep32.o'); debug=code_sections(elf)
 result={'stage':'compare','text_identical':original==debug,'executable_sections':len(original)}
 if original==debug:
  tool=pathlib.Path(compile_command[0]).parent/'llvm-addr2line'
  result['addr2line_exists']=tool.is_file()
  if tool.is_file():
   p=subprocess.run([str(tool),'-e',str(elf),'-f','-i','0x9b10'],capture_output=True,text=True,timeout=20)
   (root/'fault-lines-source.txt').write_text(p.stdout+p.stderr)
   result['map_exit']=p.returncode
   locations=[]
   for line in p.stdout.splitlines():
    if re.search(r':\d+',line):
     name=line.replace(str(root/'source')+'/', '')
     locations.append(name[-110:])
   result['locations']=locations[:3]
(root/'fault-lines-result.json').write_text(json.dumps(result,separators=(',',':')))
print(json.dumps(result,separators=(',',':')))
'''
shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
shell += "python3 - <<'PY'\n" + remote + '\nPY\n'
completed = subprocess.run(['ssh', *ssh_options(), 'root@90.90.93.86', 'bash', '-s'],
                           input=shell.encode(), capture_output=True, timeout=420)
pathlib.Path('ep32-saved-3ca6e03-fault-source.log').write_bytes(completed.stdout + completed.stderr)
assert completed.returncode == 0, 'Saved fault source mapping helper failed'
output = json.dumps(json.loads(completed.stdout), separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
