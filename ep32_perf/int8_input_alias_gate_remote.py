"""Close a96 input-owned alias/queue proof using generated parameter and event evidence."""
import pathlib,json,re,hashlib,collections,sys
R=pathlib.Path('/root/tilexr-build-validation/int8-input-buffer-a96c87288b36-v1')
def read(p):
 out=[];sym=''
 for line in p.read_text().splitlines():
  m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
  if m:sym=m[2];continue
  m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
  if m and sym=='tilexr_ep_quant_mte_ablation$local':out.append((int(m[1],16),re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()))
 return out
def parts(x):
 op=x.split()[0];return op,[y.strip() for y in x[len(op):].split(',')]
def writes(x,reg):
 op,a=parts(x)
 return a and (a[0]==reg or (op.startswith('LDP') and len(a)>1 and a[1]==reg)) and not op.startswith(('ST','CMP','JUMP','SET_FLAG','WAIT_FLAG','PUSH','VF','RLS'))
def main():
 s=json.loads((R/'result.json').read_text());assert not s['experiment_launched'];cfg=json.loads((R/'cfg-liveness-analysis-constrained.json').read_text());res=[];allpass=True
 for c in cfg:
  n=c['input_buffers'];items=read(R/('n'+str(n))/'kernel.disassembly.txt');by=dict(items);idx={pc:i for i,(pc,x) in enumerate(items)};smooth=int(c['Smooth_VF_call_pc'],16);narrow=int(c['narrow_VF_call_pc'],16);gate=int(c['max_VS_wait_pc'],16)
  links=[]
  for i,(pc,x) in enumerate(items[max(0,idx[smooth]-45):idx[smooth]]):
   m=re.match(r'LD_IO.b32 (X\d+), \[X30\], #(-?\d+), #0$',x)
   if not m:continue
   reg=m[1]
   for a,ins in items[idx[gate]+1:idx[narrow]]:
    z=re.match(r'INSERT (X\d+), '+reg+r', #0, #31$',ins)
    if not z:continue
    if any(writes(op,reg) for q,op in items if pc<q<a):continue
    before_refs=[(q,op) for q,op in items if pc<q<smooth and (re.match(r'MOV X\d+, '+reg+'$',op) or re.match(r'INSERT X\d+, '+reg+r', #0, #31$',op))]
    if not before_refs:continue
    packed=z[1];pushes=[(q,op) for q,op in items if a<q<narrow and op.startswith('PUSH_PB ') and packed in parts(op)[1]]
    if not pushes:continue
    links.append({'input_pointer_load':hex(pc)+':'+x,'shared_scalar_register':reg,'frame_offset':int(m[2]),'Smooth_parameter_reference':[hex(q)+':'+op for q,op in before_refs],'half_parameter_insert':hex(a)+':'+ins,'narrowing_parameter_push':[hex(q)+':'+op for q,op in pushes]})
  returned=[(pc,x) for pc,x in items if pc>narrow and x.startswith('RLS_BUF_V ') and x.endswith(', #1')]
  first_return=returned[0];ri=idx[first_return[0]];get=items[ri-1];assert get[1].startswith('GET_BUF_V ') and parts(get[1])[1]==parts(first_return[1])[1]
  alloc=[(pc,x) for pc,x in items if pc<int(c['Smooth_load_pc'],16) and x.startswith('GET_BUF.MTE2 ') and x.endswith(', #0')];last_alloc=alloc[-1];ai=idx[last_alloc[0]];release=items[ai+1];assert release[1].startswith('RLS_BUF.MTE2 ') and parts(release[1])[1]==parts(last_alloc[1])[1]
  old=read(pathlib.Path('/root/tilexr-build-validation/int8-input-buffer-2e4513c1d9fe-v1')/('n'+str(n))/'kernel.disassembly.txt')
  count=lambda xs:dict(collections.Counter(x.split()[0] for pc,x in xs if re.search(r'SET_FLAG|WAIT_FLAG|BAR\.',x)))
  same_events=count(items)==count(old)
  passed=bool(links) and same_events and c['coeff_cycle_query']['status']=='gate_dominates_cycle_under_inferred_CFG' and not c['coeff_cycle_query']['unresolved_indirect_pcs'];allpass=allpass and passed
  res.append({'input_buffers':n,'status':'DEPENDENCIES_CLOSED_WITH_INFERRED_CFG' if passed else 'NEEDS_MORE_EVIDENCE','pointer_links':links,'narrow_VF_pc':hex(narrow),'input_queue_return_context':[hex(q)+':'+op for q,op in items[max(0,ri-2):ri+2]],'input_queue_MTE2_allocate_context':[hex(q)+':'+op for q,op in items[max(0,ai-2):ai+3]],'same_sender_event_counts_as_compiled_only_2e45':same_events,'event_counts':count(items),'coeff_gate':{k:v for k,v in c['coeff_cycle_query'].items() if k!='cfg_edges'}})
 review={'sha':s['sha'],'status':'PASS_FOR_NUMERICAL_CHECKS' if allpass else 'NEEDS_MORE_EVIDENCE','variants':res,'proof_scope':['FP32 and input remain distinct; a96 half input pointer is carried into generated narrowing parameters.','Current input remains queue-owned until generated GET/RLS V return after narrowing VF; next same-slot MTE2 goes through existing queue GET/RLS lifecycle. No claim that API issue immediately completes all Vector instructions.','Prepare/Smooth VF completion max V_S precedes narrowing overwrite of dead BF16 input.','Normalized mode5->1 and comparison limit1 are verified live-ins. Conservative cycle query includes both max outcomes; no next Smooth issue path avoids max V_S under inferred register-JUMP decoding.','Mode7 transfer has no Vector Smooth consumer; no artificial coeff-read dependency asserted.','Register JUMP PC + sign_extend48(words)*4 remains inferred, not an official A5 ISA citation.'],'correctness_scope':'Existing exact q/scale +7680logical payload checks; full8192wire padding/gaps not asserted.','no_npu_launch':True}
 (R/'assembly-review.json').write_text(json.dumps(review,indent=2))
 brief={'sha':s['sha'],'status':review['status'],'variants':[{k:v for k,v in x.items() if k not in ['event_counts','input_queue_MTE2_allocate_context']} for x in res],'jump_semantics':'inferred','no_npu_launch':True};text=json.dumps(brief,separators=(',',':'))
 if len(text.encode())>3500:
  for x in brief['variants']:x['pointer_links']=x['pointer_links'][:1]
  text=json.dumps(brief,separators=(',',':'))
 print(text)
if __name__=='__main__':main()
