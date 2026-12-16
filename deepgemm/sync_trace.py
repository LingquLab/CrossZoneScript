"""Read-only, hash-bound inspection of selected synchronization sites."""
import hashlib,json,pathlib,re
root=pathlib.Path('D:/1-code/261216_cli_daf/deepgemm-ascend-step5-preview-tailring-npu/deepgemm-ascend-step5-preview-tailring-npu')
specs={
'deep_gemm/include/deep_gemm/mega_moe.hpp':('536c4e00441d97c45de84729f5207579fd7d4b830c44f9e9c4fbfd30641e3fad',[432,452,1268,1276,1478,1923,1934,2254,2280,2288,2305,2315,2326,2333,2400,2411,2488,2524,2548]),
'csrc/jit_kernels/mega_moe.hpp':('eeef0a77a35a45384c6bb685d3585621932b0b32d85c13d6e9d44b1108aa740b',[155,168,174,235]),
'deep_gemm/include/deep_gemm/layout/mega_moe.hpp':('62b0c19fe2a84d313f4395c2dcd4f1ef786072e6ba904a2497060be8bce4a754',[36,46,264]),
'deep_gemm/include/deep_gemm/comm/mega_moe.hpp':('75951b7793bb625b2b12eaca5eb4aa27b887ea8bcce2cf12067be5d93ec040e0',[55,164,176,226,288]),
'csrc/backends/hccl.hpp':('27b97ce0b61fab116c5db106ef1d4619acf3bb61bdd50692ea4665c85447fc1e',[87,96]),
}
out=[]
for rel,(expected,starts) in specs.items():
 p=root/rel
 text=p.read_bytes().decode('utf-8-sig').replace('\r\n','\n')
 sha=hashlib.sha256(text.encode()).hexdigest()
 assert sha==expected,'Customer source drifted since comparison: '+rel
 lines=text.splitlines()
 clips=[{'start_line':s,'lines':lines[s-1:s+6]} for s in starts]
 item={'file':rel,'normalized_sha256':sha,'clips':clips}
 if rel.endswith('mega_moe.hpp') and '/layout/' not in rel and '/comm/' not in rel:
  decl=[]
  for n,line in enumerate(lines,1):
   if re.search(r'__global__|__aicore__.*(?:inline|forceinline__).*void|^template\s*<',line):
    if '__global__' in line or ('__aicore__' in line and '(' in line):
     decl.append({'line':n,'declaration':line.strip()})
  item['kernel_and_function_declarations']=decl[:50]
 if rel.startswith('csrc/jit'):
  patterns=r'get_env|std::getenv|kUseCombinePoison|combine_poison|combine_sentinel|comm_workers|split_comm|dual_vector|tail_ring|tailring|use_urma|use_combine|is_low_latency|\.num_ranks|\.num_comm|\.use_'
  item['compile_option_index']=[{'line':n,'text':line.strip()} for n,line in enumerate(lines,1) if re.search(patterns,line,re.I)][:85]
 if '/layout/' in rel:
  item['ready_encoding_index']=[{'line':n,'text':line.strip()} for n,line in enumerate(lines,1) if re.search(r'combine_ready|kNumProgressShards|kCombineSent|kNumCompletion|kProgress|epoch',line)][:40]
 if '/comm/' in rel:
  item['ordering_and_counter_index']=[{'line':n,'text':line.strip()} for n,line in enumerate(lines,1) if re.search(r'asc_threadfence|asc_atomic|notify|DSB_|metadata_ready|completed\s*[+>=]',line)][:40]
 out.append(item)
encoded=json.dumps({'read_only':True,'hash_bound_to_comparison':True,'files':out},ensure_ascii=False)
assert len(encoded.encode())<48000,'Evidence exceeds budget'
print(encoded)
