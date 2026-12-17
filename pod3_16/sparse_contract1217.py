"""固定433b607稀疏接收布局；构建与性能任务共用的身份和路径。"""
import hashlib
from pathlib import Path

PIN='433b607cfbc9563b37839cf27f98e1d993003941'
BATCH='pod3sparse1217'
ROOT=Path('/home/cyj/combine32-compare')
RECIPE=ROOT/BATCH/'ep16/recipe'
SNAPSHOT=ROOT/'pushonly1217-sparse433b607'
WORK=ROOT/'pod3sparse1217-ep16-work'
LIBRARY='deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'
LOCK='/tmp/megamoe-eight-npu.lock'
MEGA='deep_gemm/include/deep_gemm/ep64_dispatch/mega_moe.hpp'
PHASE='deep_gemm/include/deep_gemm/ep64_dispatch/phase_trace.hpp'
ORIGINAL={
 MEGA:'b72f527cb0509c2bb1470a7a17097095ddefb13dbd1fe3027337ed4dbd15255a',
 PHASE:'9f8ec379913516dbb3d103662b27f7d3237f766abb094fcc73b14c00f0d3fbb4',
 'deep_gemm/include/deep_gemm/ep64_dispatch/layout.hpp':'5cb6e0edce813e6107465590dce19d895399b15096d6e1839dd20a9a5db21905',
 'csrc/apis/mega_moe.hpp':'c6b71343c68ae43b68598ba61596ee4e9d889ac0b2b885fcde1d0ac917203131',
 'csrc/apis/aclnn.hpp':'e5e16c1276ed0efe91292d4999d539fe6fd7d03b4b88851cbb3445fe21fe74d9',
 'tests/megamoe_tilexr_dispatch.py':'58d291a6c301feb167cd618722d45f70450cb8c87c6b8f83728bcef92f901f27'}
DIAGNOSTIC={MEGA:'e413d499ef26480639b91976dc3d225c4ae97d7c3288d039a012cf306fc5953a',
 PHASE:'869b2412c7c366909a4929caa6c08df2413ca1d528c18de5d25f25180fdff2a8'}


def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def once(text,before,after):
    assert text.count(before)==1,'SPARSE_PATCH_CONTEXT_COUNT'
    return text.replace(before,after)


def patch_aclnn(text):
    # 复用既有CANN9.2.1的Host编译兼容处理，不涉及被测Combine路径。
    text=once(text,'#include <aclnnop/aclnn_gemm_syrk.h>\n','')
    begin=text.index('static void batched_syrk(');end=text.index('\nstatic void batched_symm(',begin)
    return text[:begin]+'static void batched_syrk(const torch::Tensor&, const torch::Tensor&) {\n    throw std::runtime_error("batched_syrk unsupported by CANN 9.2.1");\n}\n'+text[end:]
