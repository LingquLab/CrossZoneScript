import hashlib,json,pathlib,re
root=pathlib.Path('D:/1-code/261216_cli_daf/deepgemm-ascend-step5-preview-tailring-npu/deepgemm-ascend-step5-preview-tailring-npu')
specs={
'deep_gemm/include/deep_gemm/mega_moe.hpp':('536c4e00441d97c45de84729f5207579fd7d4b830c44f9e9c4fbfd30641e3fad',[432,439,1268,1939,1947,2280,2293,2320,2335,2400,2411,2484,2533,2542,2553]),
'csrc/jit_kernels/mega_moe.hpp':('eeef0a77a35a45384c6bb685d3585621932b0b32d85c13d6e9d44b1108aa740b',[43,90,168,175,248]),
'deep_gemm/include/deep_gemm/comm/mega_moe.hpp':('75951b7793bb625b2b12eaca5eb4aa27b887ea8bcce2cf12067be5d93ec040e0',[164,275,290,329,340]),
}
report=[]
for rel,(sha,starts) in specs.items():
 text=(root/rel).read_bytes().decode('utf-8-sig').replace('\r\n','\n')
 assert hashlib.sha256(text.encode()).hexdigest()==sha,'Source identity changed: '+rel
 lines=text.splitlines()
 item={'file':rel,'sha256':sha,'excerpts':[{'start_line':n,'lines':lines[n-1:n+6]} for n in starts]}
 if rel=='deep_gemm/include/deep_gemm/mega_moe.hpp':
  item['dispatch_call_sites']=[]
  for i,line in enumerate(lines):
   if i>2430 and re.search(r'aiv0_fp8_comm_pipeline|aiv1_epilogue_comm|aiv0_weight_pipeline|aiv_fused_input_prep|combine_reduce',line):
    s=max(0,i-3)
    item['dispatch_call_sites'].append({'start_line':s+1,'lines':lines[s:s+7]})
 if rel.startswith('csrc/jit'):
  item['option_lines']=[{'line':n,'text':line.strip()} for n,line in enumerate(lines,1) if re.search(r'routed_fp8|routed_bf16|fused_input_prep|enable_combine_poison|num_active_cores|DG_MEGA_MOE|args\.low_latency',line)][:55]
 report.append(item)
encoded=json.dumps({'read_only':True,'hashes_verified':True,'files':report},ensure_ascii=False)
assert len(encoded.encode())<30000
print(encoded)
