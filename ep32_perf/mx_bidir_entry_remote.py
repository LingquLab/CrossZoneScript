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
first=[hex(pc)+':'+x for pc,x in a[:48]];dma=[hex(pc)+':'+x for pc,x in a if 'MOV_OUT_TO_UB' in x or 'MOV_UB_TO_OUT' in x];cnt=[]
for i,(pc,x) in enumerate(a):
 if 'SYS_CNT' in x:cnt.append([hex(pc),[hex(q)+':'+z for q,z in a[max(0,i-3):i+3]]])
head=pathlib.Path('/usr/local/Ascend/cann-9.3.0/include/acl/acl_rt.h').read_text(errors='replace');attrs=[x.strip() for x in head.splitlines() if 'CORE_NUM' in x or 'VECTOR' in x and 'ACL_DEV_ATTR' in x]
d={'entry':first,'dma':dma,'counters':cnt,'VF_calls':vi,'attr_enums':attrs,'special_core_regs':[hex(pc)+':'+x for pc,x in a if re.search(r'COREID|BLOCK|SYS_CNT',x)]};(R/'bidir-entry-and-window-focus.json').write_text(json.dumps(d,indent=2))
# Send ABI/core and window batch; full DMA list remains local for the next gate.
o={'entry':first,'counters':cnt,'VF_calls':vi,'attr_enums':attrs,'no_npu_launch':True};t=json.dumps(o,separators=(',',':'))
if len(t.encode())>3800:o['entry']=first[:32];o['counters']=[[pc,z[1:5]] for pc,z in cnt];t=json.dumps(o,separators=(',',':'))
assert len(t.encode())<3950;print(t)
