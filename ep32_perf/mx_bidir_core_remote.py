import pathlib,json,re,hashlib
def parse(p):
 fs={};cur=None
 for line in p.read_text().splitlines():
  m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
  if m:cur=int(m[1],16);fs[cur]={'name':m[2],'ins':[]};continue
  m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
  if m and cur is not None:fs[cur]['ins'].append((int(m[1],16),re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()))
 return fs

def calls(fs,entry=0):
 vals={};out=[]
 for pc,ins in fs[entry]['ins']:
  op=ins.split()[0];a=[x.strip() for x in ins[len(op):].split(',')];dest=a[0] if a else '';v=None
  try:
   if op=='MOVI':v=int(a[1][1:])
   elif op=='MOVK' and vals.get(dest) is not None:
    shift=int(a[2][1:])*16;v=(vals[dest]&~(65535<<shift))|(int(a[1][1:])<<shift)
   elif op=='MOV':v=pc if a[1]=='PC' else vals.get(a[1])
   elif op.startswith('SHLI'):
    base=vals.get(dest if len(a)==2 else a[1]);v=base<<int(a[-1][1:]) if base is not None else None
   elif op.startswith('ADD.') and vals.get(a[1]) is not None and vals.get(a[2]) is not None:v=vals[a[1]]+vals[a[2]]
   elif op=='VF':
    t=vals.get(dest);name=fs.get(t,{}).get('name','');role=next((k for k in ['ComputeMaxExp','ComputeScale','ComputeFp8Data','VecCopy'] if k in name),'other');out.append({'pc':hex(pc),'target':hex(t) if t is not None else None,'role':role})
  except (IndexError,ValueError):pass
  if dest.startswith('X') and not op.startswith(('ST','CMP','JUMP','SET_FLAG','WAIT_FLAG','PUSH','VF','RLS')):vals[dest]=v
 return out

R=pathlib.Path('/root/tilexr-build-validation/mxfp8-bidir-5401975a34ed-v1');fs=parse(R/'n2/kernel.disassembly.txt');addr=next(k for k,v in fs.items() if v['name']=='tilexr_ep_quant_mte_bidirectional$local');a=fs[addr]['ins'];vi=calls(fs,addr)
d=json.loads((R/'bidir-static-inventory.json').read_text());focus=d['focus'][hex(addr)];dma=[]
for pc,ctx in focus['dma_contexts'].items():dma.append({'pc':pc,'context':ctx[-6:]})
# Non-kernel device attribute queries from the version-matched installed ACL header.
import ctypes,subprocess,os
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null; env -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
query="import ctypes,json;lib=ctypes.CDLL('/usr/local/Ascend/cann-9.3.0/lib64/libascendcl.so');lib.aclInit.argtypes=[ctypes.c_char_p];lib.aclrtGetDeviceInfo.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.POINTER(ctypes.c_int64)];init=lib.aclInit(None);rows=[];\nfor d in [8,12]:\n for attr in [201,204]:\n  v=ctypes.c_int64();rc=lib.aclrtGetDeviceInfo(d,attr,ctypes.byref(v));rows.append({'device':d,'attribute':attr,'exit':rc,'value':v.value})\nprint(json.dumps({'init_exit':init,'attributes':rows,'finalize_exit':lib.aclFinalize()}))"
z=subprocess.run(['/usr/bin/python3','-c',query],env=env,capture_output=True,text=True,timeout=60);(R/'device-capability-query.stdout').write_text(z.stdout);(R/'device-capability-query.stderr').write_text(z.stderr);assert z.returncode==0,z.stderr[-300:];cap=json.loads(z.stdout.splitlines()[-1]);(R/'device-capabilities.json').write_text(json.dumps(cap,indent=2))
o={'dma_pcs':[x['pc'] for x in dma],'core_offset_context':focus['entry'][32:75],'device_capabilities':cap,'no_npu_launch':True};(R/'bidir-core-capability-focus.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
