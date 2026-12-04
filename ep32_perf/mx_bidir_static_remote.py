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

R=pathlib.Path('/root/tilexr-build-validation/mxfp8-bidir-5401975a34ed-v1');s=json.loads((R/'result.json').read_text());assert not s['experiment_launched'] and s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW';p=R/'n2/kernel.disassembly.txt';assert hashlib.sha256(p.read_bytes()).hexdigest()==s['builds'][0]['disassembly_sha256'];fs=parse(p)
funcs=[{'pc':hex(pc),'name':v['name'],'instructions':len(v['ins'])} for pc,v in fs.items()];targets={pc:v for pc,v in fs.items() if 'bidirectional' in v['name'] or 'BidirBarrier' in v['name'] or 'RunQuantMte' in v['name']}
focus={}
for addr,f in targets.items():
 a=f['ins'];vf=calls(fs,addr);events=[(hex(pc),x) for pc,x in a if re.search(r'FLAG|BAR\.|SYS_CNT|COREID|BLOCK|LOOP_SIZE',x)];dma=[(i,pc,x) for i,(pc,x) in enumerate(a) if 'MOV_OUT_TO_UB' in x or 'MOV_UB_TO_OUT' in x];ctx={hex(pc):[hex(q)+':'+z for q,z in a[max(0,i-6):i+4]] for i,pc,x in dma};focus[hex(addr)]={'name':f['name'],'entry':[hex(pc)+':'+x for pc,x in a[:75]],'events':events,'dma_contexts':ctx,'VF_calls':vf}
(R/'bidir-static-inventory.json').write_text(json.dumps({'sha':s['sha'],'functions':funcs,'focus':focus},indent=2))
header=[]
for f in [pathlib.Path('/usr/local/Ascend/cann-9.3.0/include/acl/acl_rt.h'),pathlib.Path('/usr/local/Ascend/cann-9.3.0/include/acl/acl_base.h')]:
 if f.exists():
  lines=f.read_text(errors='replace').splitlines()
  for i,l in enumerate(lines):
   if 'CORE_NUM' in l or 'aclrtGetDeviceInfo' in l or 'aclrtDevAttr' in l:header.extend(lines[max(0,i-2):i+3])
(R/'device-capability-header-evidence.txt').write_text('\n'.join(header))
out={'status':'READ_ONLY_NOT_RELEASE','function_count':len(funcs),'new_functions':[{'pc':hex(k),'name':v['name'][:96],'instructions':len(v['ins'])} for k,v in targets.items()],'new_function_counts':{k:{'instructions':len(targets[int(k,16)]['ins']),'dma_sites':len(v['dma_contexts']),'VF_calls':v['VF_calls'][:3]} for k,v in focus.items()},'device_attr_header':[x[:120] for x in header[:8]],'no_npu_launch':True};t=json.dumps(out,separators=(',',':'));assert len(t.encode())<3900;print(t)
