"""Compile line tables off device and map saved failure PCs without launching tests."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import hashlib,json,pathlib,re,shlex,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1');cache=root/'fixed-clean512-v1/candidate-jit-cache/cache/dispatch.8c562f2aecb7a17fe60928040fcdf021';d=root/'pc-line-map-v1';assert not d.exists(),'Inspect prior mapping first';d.mkdir()
r={'device_launch':False,'status':'PREPARING','original_sha256':hashlib.sha256((cache/'kernel.o').read_bytes()).hexdigest()}
try:
 m=json.loads((cache/'meta.json').read_text());command=m['command']
 r['command_type']=type(command).__name__
 if isinstance(command,str):args=shlex.split(command)
 elif isinstance(command,list):args=list(command)
 else:raise RuntimeError('Unsupported compiler command structure')
 assert args and pathlib.Path(args[0]).name=='bisheng','Unexpected compiler command'
 assert '-o' in args,'Compiler output option missing'
 args[args.index('-o')+1]=str(d/'kernel.debug.o')
 args.append('-gline-tables-only')
 for x in args:
  if isinstance(x,str) and x.endswith('.asc'):assert pathlib.Path(x).is_file(),'Compiler source unavailable'
 p=subprocess.run(args,capture_output=True,text=True,timeout=240,cwd=cache)
 (d/'compile.stdout.log').write_text(p.stdout);(d/'compile.stderr.log').write_text(p.stderr)
 r['compile_rc']=p.returncode
 if p.returncode:raise RuntimeError('Line-table compile failed: '+p.stderr[-900:])
 bindir=pathlib.Path(args[0]).parent
 objdump=bindir/'llvm-objdump';objcopy=bindir/'llvm-objcopy';addr=bindir/'llvm-addr2line'
 r['text_hashes']={}
 for label,obj in [('original',cache/'kernel.o'),('debug',d/'kernel.debug.o')]:
  out=d/(label+'.text');q=subprocess.run([str(objcopy),'--dump-section','.text='+str(out),str(obj)],capture_output=True,text=True,timeout=20)
  if q.returncode==0:r['text_hashes'][label]=hashlib.sha256(out.read_bytes()).hexdigest()
 r['same_text']=len(r['text_hashes'])==2 and len(set(r['text_hashes'].values()))==1
 if r['same_text']:
  q=subprocess.run([str(addr),'-e',str(d/'kernel.debug.o'),'-f','-i','0x7f08','0x7f88','0x7c34','0x4f6c'],capture_output=True,text=True,timeout=20)
  r['pc_lines']=q.stdout[-5000:];r['addr2line_rc']=q.returncode
 else:
  q=subprocess.run([str(objdump),'-d','--line-numbers',str(d/'kernel.debug.o')],capture_output=True,text=True,timeout=30)
  lines=q.stdout.splitlines();r['trap_contexts']=['\n'.join(lines[max(0,i-5):i+2])[:1000] for i,x in enumerate(lines) if re.search(r'\bTRAP\b',x)][:14]
 r['status']='MAPPED' if r['same_text'] else 'DEBUG_TEXT_CHANGED'
except Exception as e:r.update(status='MAPPING_FAILED',error=str(e)[:1200])
(d/'receipt.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=320)
if p.returncode:raise RuntimeError(p.stderr[-600:])
print(p.stdout.strip())
