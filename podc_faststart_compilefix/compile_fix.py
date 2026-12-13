"""Only repair compile errors in the isolated ec797c0 device header; retain provenance."""
import hashlib,json
PATCH_ID='ec797c0-compile-fix-v1'
CHANGES=[('constexpr uint32_t fast_experts = min(layout::kDispatchFastExperts, experts_per_rank);', 'constexpr uint32_t fast_experts = layout::kDispatchFastExperts < experts_per_rank ? layout::kDispatchFastExperts : experts_per_rank;'), ('constexpr uint32_t metadata_cores = min(max(kConfig.num_ranks,\n                    ceil_div(kConfig.num_experts, uint32_t{layout::kL2SectorBytes / sizeof(uint32_t)})), kNumAICores);', 'constexpr uint32_t count_cores = ceil_div(kConfig.num_experts, uint32_t{deep_gemm::kL2SectorBytes / sizeof(uint32_t)});\n                constexpr uint32_t route_cores = kConfig.num_ranks > count_cores ? kConfig.num_ranks : count_cores;\n                constexpr uint32_t metadata_cores = route_cores < kNumAICores ? route_cores : kNumAICores;')]
TARGET='deep_gemm/include/deep_gemm/mega_moe.hpp'

def apply(snapshot):
 manifest_path=snapshot/'source-manifest.json';manifest=json.loads(manifest_path.read_text())
 if manifest.get('source_patch'):
  assert manifest['source_patch']['id']==PATCH_ID
  return manifest
 p=snapshot/TARGET;data=p.read_bytes();text=data.decode()
 # Changes are exact and preserve every original newline byte outside edited expressions.
 for before,after in CHANGES:
  if b'\r\n' in data:before=before.replace('\n','\r\n');after=after.replace('\n','\r\n')
  assert text.count(before)==1,before
  text=text.replace(before,after)
 (snapshot/'original-source-manifest.json').write_bytes(manifest_path.read_bytes())
 fixed=text.encode();p.write_bytes(fixed)
 manifest['source_modified']=True
 manifest['source_patch']=dict(id=PATCH_ID,target=TARGET,original_sha256=hashlib.sha256(data).hexdigest(),patched_sha256=hashlib.sha256(fixed).hexdigest(),purpose='namespace and constexpr compilation compatibility only')
 assert manifest['files'][TARGET]==manifest['source_patch']['original_sha256']
 manifest['files'][TARGET]=manifest['source_patch']['patched_sha256']
 manifest_path.write_text(json.dumps(manifest,indent=2));return manifest
