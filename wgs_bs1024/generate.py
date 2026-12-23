from pathlib import Path
import hashlib,sys
src=Path(sys.argv[1])
base=src/'tests/megamoe_pooled'
def checked(name,sha):
    b=(base/name).read_bytes()
    assert hashlib.sha256(b).hexdigest()==sha,name
    return b.decode()
checked('swiglu_ref.hpp','83c56e8b1b7ffb1bcbdea6196d574890f9a483631fc20442377e1bcc5c80c86e')
checked('wgs_stage2_npu.asc','98487fe41277cdace9c5d07554f648e5a9917ca814119a9cab437ad380d7bd25')
w=checked('wgs_stage2_npu_host.cpp','27c2c4aee82e850eb6a4c624dffba86960cbb13d258cdbb9a671265854e2284f')
f=checked('full5_distributed_host.cpp','697bddd58e8f497f1075c60a939c807357f06dadf7cd969bbcc4dc1f82a350a3')
w=w[:w.index('static void run_functional_tests')]
for a,b in [('sh.num_ranks = 1u;', 'sh.num_ranks = 64u;'),('sh.num_topk = 1u;', 'sh.num_topk = 6u;'),('sh.num_experts = L;', 'sh.num_experts = 64u*L;'),('aclrtMalloc(&d_ws, static_cast<size_t>(rt.total_bytes)','aclrtMalloc(&d_ws, 30ull*static_cast<size_t>(rt.total_bytes)'),('gmm_dynamic_l2_evict = 1u;', 'gmm_dynamic_l2_evict = 0u;'),('gmm_deferred_fix_publish = 1u;', 'gmm_deferred_fix_publish = 0u;')]:
    assert w.count(a)==1,a
    w=w.replace(a,b)
w+='\nnamespace p = deep_gemm::megamoe_pooled;\n'+f[f.index('inline uint32_t mix_hash'):f.index('struct VerifyMetrics')]
Path('fixture.hpp').write_text(w+'\n}\n')
