
helper='include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_send.hpp'
assert sha(installed/helper)==sha(src/'deep_ep'/helper)=='8e2704cadffa823fbba16f606a3e7bb1b529fbf70e004a6146f702c4f93c7b64'
oracle=src/'tests/elastic/ep16_smooth_reference.py'
assert sha(oracle)=='bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'
assert 'dispatch_smooth_compact_jit' in (src/'tests/elastic/test_ep_low_latency.py').read_text()
s.update(smooth_helper_sha256=sha(installed/helper),oracle_sha256=sha(oracle),production_logic_revision=REV,test_revision=REV,source_branch='codex/ep16-smooth-recv-quant-pipeline',architecture='recv-quant-pipeline',device_launch=False)

for n in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:
 assert (src/'tests/elastic'/n).is_file(), 'Missing same-pin ST dependency: '+n
compact_headers={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact.hpp': 'c53105d9614c33ec539775cdd598c4d8ef64ff36bc161e25cf7a5d3cd95324c0', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_quant_pipeline_recv.hpp': '2d5b35279fe03d5c1d2dfc7a938ca5a1ba4156e9882000ab801df58630e93e84', 'include/deep_ep/impls/ep/ubx_ep16/quant_pipeline_receiver_engine.h': '7e22dc3bf66417a76d6aa13f9813fbde5796d142eac3f097891b9ba87489c2f6', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant_fused.h': '941056cc68a6b0538cbcf00eae5bb3e1b9e0707b58fcbde8f32ab6ffbd9cebee', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': 'adda599010c56e756039e565e0f6afea28435ea980de514070ac6fbb7d8d66e3', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': '36468c832cd942425f65e45550c4a3b982bf698cc14496742fa90cf7ecc1c5d4', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/compact_receiver_engine.h': '562e60e87b86f0be52d4d3816ec801eebd1c8ef3c2d0adc316c6b8fb684d1308', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant.hpp': '5170cf553d23a38f90157e581f7939168155e0b5f58c77456b8966a74621e208'}
unchanged_parent_headers={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': 'adda599010c56e756039e565e0f6afea28435ea980de514070ac6fbb7d8d66e3', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': '36468c832cd942425f65e45550c4a3b982bf698cc14496742fa90cf7ecc1c5d4', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/compact_receiver_engine.h': '562e60e87b86f0be52d4d3816ec801eebd1c8ef3c2d0adc316c6b8fb684d1308', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant.hpp': '5170cf553d23a38f90157e581f7939168155e0b5f58c77456b8966a74621e208'}
import zipfile
with zipfile.ZipFile(s['wheel']) as w:
 for name,digest in compact_headers.items():
  assert sha(installed/name)==sha(src/'deep_ep'/name)==digest
  assert hashlib.sha256(w.read('deep_ep/'+name)).hexdigest()==digest
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()=='fa7a54b3b7a06d9037516bd3e77a53284240ea40'
for n,digest in unchanged_parent_headers.items():
 assert hashlib.sha256(subprocess.check_output(['git','-C',str(src),'show','00c508b0af8eadf915a0bfab2f079c47d905ca83:deep_ep/'+n])).hexdigest()==digest,'Parent BF16 IO/global quant changed: '+n
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^^'],text=True).strip()=='00c508b0af8eadf915a0bfab2f079c47d905ca83'
s.update(compact_header_sha256=compact_headers,production_base_revision='00c508b0af8eadf915a0bfab2f079c47d905ca83',functional_revision='fa7a54b3b7a06d9037516bd3e77a53284240ea40',unchanged_parent_header_sha256=unchanged_parent_headers)
assert info['ll_reference_profile'] is False
probe="import torch,torch_npu;from deep_ep._native import require_native;n=require_native('OFF diagnostic identity');assert n.low_latency_reference_profile_enabled is False;assert not torch.npu.is_initialized();print('OFF_CPU_IDENTITY_PASS')"
assert 'OFF_CPU_IDENTITY_PASS' in run('cpu-OFF-identity',[s['python'],'-c',probe])
s['reference_profile_enabled']=False
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))
