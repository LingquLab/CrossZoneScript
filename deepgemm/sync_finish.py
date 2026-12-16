import pathlib,json,hashlib,re
root=pathlib.Path('D:/1-code/261216_cli_daf/deepgemm-ascend-step5-preview-tailring-npu/deepgemm-ascend-step5-preview-tailring-npu')
p=root/'deep_gemm/include/deep_gemm/mega_moe.hpp'
t=p.read_bytes().decode('utf-8-sig').replace('\r\n','\n')
assert hashlib.sha256(t.encode()).hexdigest()=='536c4e00441d97c45de84729f5207579fd7d4b830c44f9e9c4fbfd30641e3fad'
lines=t.splitlines()
clips=[{'purpose':'worker/count context or atomic submission','start_line':n,'lines':lines[n-1:n+6]} for n in [1217,1224,1816,1823,1954,577]]
for i,line in enumerate(lines[:617]):
 if 'copy_gm_to_ub(' in line:
  clips.append({'purpose':'receiver input transfer; retain cache argument','start_line':i+1,'lines':lines[i:i+7]})
index=[{'line':n,'text':line.strip()} for n,line in enumerate(lines,1) if re.search(r'kCommWorkers\s*=|comm_worker_idx\s*=|kActiveAICores\s*=|kNumProgressShards|push\.m_idx_in_block\s*\+=',line)]
print(json.dumps({'file':'deep_gemm/include/deep_gemm/mega_moe.hpp','sha256_verified':True,'clips':clips,'worker_index':index[:40]},ensure_ascii=False))
