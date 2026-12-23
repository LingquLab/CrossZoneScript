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
w=w[:w.index("static void run_functional_tests")]
a="aclrtMalloc(&d_ws, static_cast<size_t>(rt.total_bytes)"
assert w.count(a)==1
w=w.replace(a,"aclrtMalloc(&d_ws, 30ull*static_cast<size_t>(rt.total_bytes)")
Path("base.hpp").write_text(w+"\n}\n")

# Private 2-pass test. The layout has 12 visit records but only six real
# experts, and three rotating FP8 slots per layer. No changes to the repository.
def visits(text,shape):
    for before,after in [
        ('gmm_private_bytes(B, L)','gmm_private_bytes(B, 2u*L)'),
        ('CHECK(build_region_table('+shape+',','auto visit_shape='+shape+'; visit_shape.num_experts*=2; CHECK(build_region_table(visit_shape,'),
        ('const uint32_t L = '+('host_cfg.shape' if shape=='sh' else shape)+'.local_experts();',
         'const uint32_t L = 2u*'+('host_cfg.shape' if shape=='sh' else shape)+'.local_experts();')]:
        assert text.count(before)==1,before
        text=text.replace(before,after)
    return text
w=visits(w,'sh')
Path('fixture.hpp').write_text(w+'\n}\n')
mod=Path('deep_gemm/megamoe_pooled')
def patch(name,subs):
    rel=mod/name
    text=(src/'deep_gemm/include'/rel).read_text()
    for a,b,count in subs:
        assert text.count(a)==count,(name,a)
        text=text.replace(a,b)
    dst=Path('overlay')/rel
    dst.parent.mkdir(parents=True,exist_ok=True)
    dst.write_text(text)
check='__aicore__ bool is_weight_ready_for_block(uint32_t layer_idx, uint32_t expert) const {'
patch('gmm/gmm_scheduler.hpp',[
    ('L(run_cfg.shape.local_experts()),','L(2u * run_cfg.shape.local_experts()),',1),
    (check,check+'''
        // Ordered visits per layer. Both halves are exactly four full M blocks.
        if (expert >= L) return false;
        if (expert != 0u) {
            const auto& prev = experts[expert - 1u];
            if ((layer_idx == 0u ? prev.w1_retired_blocks : prev.w2_retired_blocks) < 4u)
                return false;
            if (expert == 6u && layer_idx == 0u && prev.w2_retired_blocks < 4u)
                return false;
        }''',1)])
patch('gmm/gmm_kernel.hpp',[
    ('wsf_slice_elem_offset(task.expert,','wsf_slice_elem_offset(task.expert % 6u,',2),
    ('(cfg.gmm_dynamic_l2_evict != 0u && is_last_reader)',
     '((WGS_LOOKAHEAD || cfg.gmm_dynamic_l2_evict != 0u) && is_last_reader)',1)])
patch('weights/config.hpp',[
    ('    plan.local_experts = ', '    plan.local_experts = 2u * (',2),
    (' / run.shape.num_ranks) : 0u;', ' / run.shape.num_ranks) : 0u);',1),
    (' / plan.num_ranks) : 0u;', ' / plan.num_ranks) : 0u);',1),
    ('_expert_byte_offset(expert, hidden,','_expert_byte_offset(expert % 6u, hidden,',2)])
keep='asc_store_l2_cache_mode::NORMAL_FIRST_VICTIM'
patch('weights/kernel.hpp',[(keep,'(WGS_LOOKAHEAD ? asc_store_l2_cache_mode::NORMAL_LAST_VICTIM : '+keep+')',1)])
count='remaining_slots += 1u + (L - 1u - e) / kWeightPoolSlots;'
patch('weights/engine.hpp',[(count,count+'''
#if WGS_LOOKAHEAD
                    // Only current + next visit per layer. Also keep the original
                    // same-slot generation check below for overwrite protection.
                    if (e >= 2u) {
                        const uint32_t prior = e - 2u;
                        if (MemOps::load32(signal_ptr(plan.workspace_base, free_reg, prior % kWeightPoolSlots))
                            < weight_round(prior)) continue;
                    }
#endif''',1)])
if '--cpu' in sys.argv:
    cpu=(base/'test_wgs_cpu.cpp').read_text().split('void test_readme_examples()')[0]
    cpu=visits(cpu,'cfg.shape').replace('_k32_slice_byte_offset(expert,','_k32_slice_byte_offset(expert % 6u,').replace('wsf_expert = task.expert;', 'wsf_expert = task.expert % 6u;')
    Path('cpu/env.hpp').write_text(cpu+'\n}\n')
# Flat BS1024 snapshots only. The smallest unreleased slot visit sets the
# current four-block working set. cur_expert advances after WFree.
sched=Path('overlay')/mod/'gmm/gmm_scheduler.hpp'
source=sched.read_text()
for layer,label in [(0,'Priority 3: Routed GMM1'),(1,'Priority 2: Routed GMM2')]:
    start=source.index(label)
    loop='            for (uint32_t s = 0u; s < B; ++s) {'
    pos=source.index(loop,start)
    source=source[:pos]+f"""#if WGS_FRONTIER
            uint32_t first_v = L;
            for (uint32_t slot = 0; slot < kWeightPoolSlots; ++slot) {{
                const uint32_t v = hdr->cur_expert[{layer}][slot];
                if (v < first_v) first_v = v;
            }}
            const uint32_t first = first_v * 4u;
            const uint32_t limit = first_v < L ? first + 4u : first;
            for (uint32_t s = first; s < limit; ++s) {{
#else
{loop}
#endif""" + source[pos+len(loop):]
sched.write_text(source)
# BS1024 specialisation. Keep the scalar reference and its accounting intact.
# Transform only the device address decomposition. A contiguous K32 strip
# interval runs across NZ N512 boundaries with no gaps in either layout.
kp=Path('overlay')/mod/'weights/kernel.hpp'
code=kp.read_text()
def replace_once(s,old,new):
    assert s.count(old)==1,old
    return s.replace(old,new)
code=replace_once(code,'const uint32_t n_blocks = plan.layer_n_blocks(layer_idx);','''const uint32_t n_blocks = plan.layer_n_blocks(layer_idx);
#if WGS_LOOKAHEAD
        const uint32_t strips = K / kMxGroupSize;
        const uint32_t per_worker = strips * n_blocks / 16u;
        range = K32Range{lane * per_worker, (lane + 1u) * per_worker};
#endif''')
code=replace_once(code,'for (uint32_t n = 0u; n < n_blocks; ++n) {','''#if WGS_LOOKAHEAD
        for (uint32_t n = 0u; n < 1u; ++n) {
#else
        for (uint32_t n = 0u; n < n_blocks; ++n) {
#endif''')
code=replace_once(code,'const uint32_t rem = range.end - k32;', '''#if WGS_LOOKAHEAD
                if ((step & 1u) && should_stop()) { stopped = true; break; }
#endif
                const uint32_t rem = range.end - k32;''')
code=replace_once(code,'static_assert(kMaxChunkK32 >=', 'uint32_t lane = 0u;\n    static_assert(kMaxChunkK32 >=')
code=replace_once(code,'expander{};', 'expander{};\n    expander.lane = local_id;')
kp.write_text(code)
# For the dedicated dispatcher variant keep worker zero polling WReady,
# WFree and ActReady. It cannot delay ready publication by executing a tile.
sched.write_text(replace_once(sched.read_text(),'const bool can_work = (ng == 1u) || (hdr->active_jobs >= 2u);',
    '''#if WGS_FRONTIER
            const bool can_work = ng == 1u;
#else
            const bool can_work = (ng == 1u) || (hdr->active_jobs >= 2u);
#endif'''))
